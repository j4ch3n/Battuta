-- FIS-293: the worker that made the previous claim of a worker type is refused the next claim of that
-- type while another worker of that type is fresh, idle and eligible. The look-back is one job only.
--
-- Presence is recorded from claim attempts, so no worker change is needed: an idle worker that
-- attempts a claim is seen, and a busy worker that does not attempt is not counted. A peer counts as
-- eligible when it was seen within the lease duration and holds no in-process claim. A type with a
-- single worker never has a peer, so it is never refused.

create table public.assignment_worker_presence (
  worker_id text primary key check (worker_id ~ '\S'),
  worker_type text not null check (worker_type ~ '\S'),
  seen_at timestamptz not null
);

-- One row per worker type: the most recent successful claimant. It survives reactivation, which clears
-- assignments.claimed_by.
create table public.assignment_last_claims (
  worker_type text primary key check (worker_type ~ '\S'),
  claimed_by text,
  claimed_at timestamptz
);

alter table public.assignment_worker_presence enable row level security;
alter table public.assignment_last_claims enable row level security;
revoke all on public.assignment_worker_presence, public.assignment_last_claims
  from public, anon, authenticated, service_role;

-- The worker_type argument was already part of the signature; only the body changes, so grants are kept.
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
  -- Presence: any claim attempt, including a refused one, shows the worker is alive and idle.
  insert into public.assignment_worker_presence(worker_id,worker_type,seen_at)
    values(p_claimed_by,p_worker_type,clock_timestamp())
    on conflict(worker_id) do update set worker_type=excluded.worker_type,seen_at=excluded.seen_at;
  -- Lock order: the type's last-claim row first, then the assignment row. Only this function takes the
  -- type row, so claims of one worker type are serialized.
  insert into public.assignment_last_claims(worker_type) values(p_worker_type) on conflict(worker_type) do nothing;
  select * into v_last from public.assignment_last_claims where worker_type=p_worker_type for update;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.worker_type<>p_worker_type then return jsonb_build_object(
    'ok',false,'code','worker_type_mismatch',
    'message','This assignment is for a different worker type. Nothing was claimed.',
    'assignment',public.assignment_view(v_row)); end if;
  -- Look back one job: refuse the previous claimant while another eligible worker of this type exists.
  if v_last.claimed_by=p_claimed_by and exists(
    select 1 from public.assignment_worker_presence w
    where w.worker_type=p_worker_type and w.worker_id<>p_claimed_by and w.seen_at>clock_timestamp()-v_lease
      and not exists(select 1 from public.assignments a
        where a.claimed_by=w.worker_id and a.claimed_at is not null and a.status='in_process')
  ) then
    return public.assignment_error('not_claimable',jsonb_build_object('assignment',public.assignment_view(v_row),
      'reason','recent_claimant'));
  end if;
  v_result:=public.assignment_claim_ready(p_project,p_assignment_id);
  if not (v_result->>'ok')::boolean then return v_result; end if;
  update public.assignments set claimed_by=p_claimed_by,claim_conversation_id=p_conversation_id,
    lease_expired_at=now()+v_lease where id=p_assignment_id returning * into v_row;
  update public.assignment_last_claims set claimed_by=p_claimed_by,claimed_at=clock_timestamp()
    where worker_type=p_worker_type;
  return public.assignment_detail(v_row);
end $$;
