-- FIS-293: the worker with the most recent claim of a worker type is refused the next claim of that type
-- until the assignment is open. The lifecycle scan opens a waiting assignment about a minute after its last
-- change; that row update is a change event workers already wake on, so the refused worker retries and is
-- allowed. Other workers of the type claim at once. The look-back is one job only.
--
-- Known limit, not repaired here: a worker whose realtime connection is dead does not receive the open
-- event, so it stays refused until its next wake. This does not change the stranding argument, which holds
-- only while the scan runs and workers are subscribed.

-- claim_open true means open to every worker of the type. New and reactivated assignments start closed.
alter table public.assignments add column claim_open boolean not null default false;

-- One row per worker type: the most recent successful claimant. It survives reactivation, which clears
-- assignments.claimed_by.
create table public.assignment_last_claims (
  worker_type text primary key check (worker_type ~ '\S'),
  claimed_by text check (claimed_by is null or claimed_by ~ '\S'),
  claimed_at timestamptz
);
alter table public.assignment_last_claims enable row level security;
revoke all on public.assignment_last_claims from public, anon, authenticated, service_role;

-- The flag stays out of the API view.
create or replace function public.assignment_view(p_row public.assignments)
returns jsonb language sql stable security definer set search_path='' as $$
  select (to_jsonb(p_row) - 'claim_open') || jsonb_build_object(
    'dependencies',coalesce((select jsonb_agg(jsonb_build_object(
      'assignment_id',a.id,'project',a.project,'status',a.status) order by a.id)
      from public.assignment_dependencies d join public.assignments a on a.id=d.prerequisite_assignment_id
      where d.assignment_id=p_row.id),'[]'::jsonb),
    'lease_expired',p_row.status='in_process' and p_row.lease_expired_at<now(),
    'ready',p_row.status='active' and p_row.claimed_at is null
      and not exists(select 1 from public.assignment_dependencies d join public.assignments a
        on a.id=d.prerequisite_assignment_id where d.assignment_id=p_row.id and a.status<>'done')
      and exists(select 1 from public.todos where assignment_id=p_row.id and status='todo')
      and not exists(select 1 from public.todos where assignment_id=p_row.id and status in ('blocked','in_progress')));
$$;

-- Reactivation closes the assignment again, so the previous claimant waits for the scan.
create or replace function public.assignment_reactivate(p_project text,p_assignment_id text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) then return public.assignment_error('invalid_input'); end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.status in ('done','cancelled') then return public.assignment_error('assignment_closed',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  if v_row.status<>'blocked' or exists(select 1 from public.todos where assignment_id=p_assignment_id and status in ('blocked','in_progress'))
    or not exists(select 1 from public.todos where assignment_id=p_assignment_id and status='todo') then return public.assignment_error('invalid_transition',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  update public.assignments set status='active',claimed_by=null,claimed_at=null,lease_expired_at=null,blocker=null,claim_open=false,
    updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond') where id=p_assignment_id returning * into v_row;
  return public.assignment_detail(v_row);
end $$;

-- Refuse the most recent claimant of the type while the assignment is closed. The refusal reuses the existing
-- not_claimable shape, so installed workers keep parsing it and move to the next candidate.
create or replace function public.assignment_claim(p_project text,p_assignment_id text,p_claimed_by text,p_worker_type text,
  p_conversation_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_result jsonb; v_lease interval; v_last public.assignment_last_claims;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id)
    or not public.assignment_nonblank(p_claimed_by) or not public.assignment_nonblank(p_worker_type)
    or p_conversation_id is null then return public.assignment_error('invalid_input'); end if;
  v_lease := public.assignment_lease_duration();
  if v_lease is null then return public.assignment_error('not_configured'); end if;
  -- Lock order: the type's last-claim row first, then the assignment row. Only this function takes the type row.
  insert into public.assignment_last_claims(worker_type) values(p_worker_type) on conflict(worker_type) do nothing;
  select * into v_last from public.assignment_last_claims where worker_type=p_worker_type for update;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.worker_type<>p_worker_type then return jsonb_build_object(
    'ok',false,'code','worker_type_mismatch',
    'message','This assignment is for a different worker type. Nothing was claimed.',
    'assignment',public.assignment_view(v_row)); end if;
  if not v_row.claim_open and v_last.claimed_by=p_claimed_by then
    return public.assignment_error('not_claimable',jsonb_build_object('assignment',public.assignment_view(v_row),'reason','claimed'));
  end if;
  v_result:=public.assignment_claim_ready(p_project,p_assignment_id);
  if not (v_result->>'ok')::boolean then return v_result; end if;
  update public.assignments set claimed_by=p_claimed_by,claim_conversation_id=p_conversation_id,
    lease_expired_at=now()+v_lease,claim_open=false where id=p_assignment_id returning * into v_row;
  update public.assignment_last_claims set claimed_by=p_claimed_by,claimed_at=clock_timestamp()
    where worker_type=p_worker_type;
  return public.assignment_detail(v_row);
end $$;

-- Open closed assignments that are ready and have been unchanged for about a minute. Readiness mirrors
-- assignment_claim_ready, so an assignment that cannot be claimed is never opened.
create function public.assignment_open_waiting()
returns integer language plpgsql security definer set search_path='' as $$
declare v_count integer;
begin
  with opened as (
    update public.assignments a set claim_open=true,
      updated_at=greatest(clock_timestamp(),a.updated_at+interval '1 microsecond')
    where a.status='active' and a.claimed_at is null and not a.claim_open
      and a.updated_at < now() - interval '1 minute'
      and not exists(select 1 from public.assignment_dependencies d join public.assignments p
        on p.id=d.prerequisite_assignment_id where d.assignment_id=a.id and p.status<>'done')
      and not exists(select 1 from public.todos t where t.assignment_id=a.id and t.status in ('blocked','in_progress'))
      and exists(select 1 from public.todos t where t.assignment_id=a.id and t.status='todo')
    returning 1)
  select count(*)::integer into v_count from opened;
  return v_count;
end $$;

create or replace function public.assignment_lifecycle_scan()
returns void language plpgsql security definer set search_path='' as $$
begin
  if not exists (select 1 from public.assignment_settings) then return; end if;
  perform public.assignment_expire_leases();
  perform public.assignment_request_progress();
  perform public.assignment_open_waiting();
end $$;

revoke all on function public.assignment_open_waiting() from public, anon, authenticated, service_role;
