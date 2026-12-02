-- Workers and Manager learn about assignment changes from Realtime on public.assignments itself,
-- so the singleton availability signal and its helper are removed. Readiness changes that touch only
-- TODOs bump the assignment row so they reach the stream too.

create function public.assignment_touch(p_assignment_id text)
returns void language sql security definer set search_path='' as $$
  update public.assignments set updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond')
    where id=p_assignment_id;
$$;
revoke all on function public.assignment_touch(text) from public,anon,authenticated,service_role;


create or replace function public.assignment_append_todos(p_project text,p_assignment_id text,p_descriptions text[])
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_start integer; v_todos jsonb;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) or not public.assignment_valid_text_array(p_descriptions) then return public.assignment_error('invalid_input'); end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.status in ('done','cancelled') then return public.assignment_error('assignment_closed',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  if v_row.status not in ('active','blocked') then return public.assignment_error('invalid_transition',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  select coalesce(max(position),0) into v_start from public.todos where assignment_id=p_assignment_id;
  if cardinality(p_descriptions)::bigint+v_start>2147483647 then return public.assignment_error('invalid_input'); end if;
  with added as (insert into public.todos(assignment_id,position,description)
    select p_assignment_id,v_start+n::integer,d from unnest(p_descriptions) with ordinality as x(d,n) returning *)
    select jsonb_agg(to_jsonb(added) order by position) into v_todos from added;
  if v_row.status='active' then perform public.assignment_touch(p_assignment_id); end if;
  return jsonb_build_object('ok',true,'todos',v_todos);
end $$;

create or replace function public.assignment_update_todo(p_project text,p_assignment_id text,p_position integer,
  p_expected_updated_at timestamptz,p_description text default null,p_status text default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_todo public.todos;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) or p_position is null or p_position<1
    or p_expected_updated_at is null or not isfinite(p_expected_updated_at)
    or (p_description is null and p_status is null) or (p_description is not null and not public.assignment_nonblank(p_description))
    or (p_status is not null and p_status<>'cancelled') then return public.assignment_error('invalid_input'); end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.status in ('done','cancelled') then return public.assignment_error('assignment_closed',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  if v_row.status not in ('active','blocked') then return public.assignment_error('invalid_transition',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  select * into v_todo from public.todos where assignment_id=p_assignment_id and position=p_position;
  if not found then return public.assignment_error('not_found'); end if;
  if v_todo.updated_at<>p_expected_updated_at then return public.assignment_error('stale_update',jsonb_build_object('todo',to_jsonb(v_todo))); end if;
  if v_todo.status in ('done','cancelled') then return public.assignment_error('invalid_transition',jsonb_build_object('todo',to_jsonb(v_todo))); end if;
  update public.todos set description=coalesce(p_description,description),status=coalesce(p_status,status),
    updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond')
    where assignment_id=p_assignment_id and position=p_position returning * into v_todo;
  if v_row.status='active' then perform public.assignment_touch(p_assignment_id); end if;
  return jsonb_build_object('ok',true,'todo',to_jsonb(v_todo));
end $$;

create or replace function public.assignment_close(p_project text,p_assignment_id text,p_status text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) or p_status is distinct from 'cancelled' then return public.assignment_error('invalid_input'); end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.status='cancelled' then return jsonb_build_object('ok',true,'assignment',public.assignment_view(v_row)); end if;
  if v_row.status='done' then return public.assignment_error('assignment_closed',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  update public.assignments set status='cancelled',closed_at=clock_timestamp(),updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond') where id=p_assignment_id returning * into v_row;
  return jsonb_build_object('ok',true,'assignment',public.assignment_view(v_row));
end $$;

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
  update public.assignments set status='active',claimed_by=null,claimed_at=null,lease_expired_at=null,blocker=null,
    updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond') where id=p_assignment_id returning * into v_row;
  return public.assignment_detail(v_row);
end $$;

create or replace function public.assignment_create_plan(p_project text,p_goal text,p_initial_todos text[],
  p_constraints text,p_depends_on_assignment_ids text[],p_worker_type text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_missing text[]; v_constraint text; v_attempt integer:=0;
begin
  if not public.assignment_valid_project(p_project) or not public.assignment_nonblank(p_goal) or p_constraints is null
    or not public.assignment_nonblank(p_worker_type)
    or not public.assignment_valid_text_array(p_initial_todos)
    or not public.assignment_valid_text_array(p_depends_on_assignment_ids,true)
    or exists(select 1 from unnest(p_depends_on_assignment_ids) d where d !~ '^[0-9a-f]{8}$') then
    return public.assignment_error('invalid_input');
  end if;
  select array_agg(d order by d) into v_missing from (select distinct unnest(p_depends_on_assignment_ids) d) refs
    where not exists(select 1 from public.assignments where id=d);
  if v_missing is not null then return public.assignment_error('missing_dependencies',jsonb_build_object('missing_assignment_ids',v_missing)); end if;
  loop
    v_attempt:=v_attempt+1;
    if v_attempt>100 then return public.assignment_error('id_exhausted'); end if;
    begin
      insert into public.assignments(id,project,goal,constraints,worker_type)
        values(left(gen_random_uuid()::text,8),p_project,p_goal,p_constraints,p_worker_type) returning * into v_row;
      exit;
    exception when unique_violation then
      get stacked diagnostics v_constraint=constraint_name;
      if v_constraint<>'assignments_pkey' then raise; end if;
    end;
  end loop;
  insert into public.todos(assignment_id,position,description)
    select v_row.id,n::integer,d from unnest(p_initial_todos) with ordinality as x(d,n);
  insert into public.assignment_dependencies(assignment_id,prerequisite_assignment_id)
    select v_row.id,d from (select distinct unnest(p_depends_on_assignment_ids) d) refs;
  return public.assignment_detail(v_row);
end $$;

-- assignment_finish was renamed to assignment_finish_owned in 20261115110000_assignment_specialists.sql.
create or replace function public.assignment_finish_owned(p_project text,p_assignment_id text,p_claimed_at timestamptz)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_error jsonb; v_unfinished jsonb;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) then return public.assignment_error('invalid_input'); end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.status='done' and v_row.claimed_at=p_claimed_at then return jsonb_build_object('ok',true,'assignment',public.assignment_view(v_row)); end if;
  v_error:=public.assignment_execution_error(v_row,p_claimed_at); if v_error is not null then return v_error; end if;
  select coalesce(jsonb_agg(to_jsonb(t) order by position),'[]'::jsonb) into v_unfinished from public.todos t where assignment_id=p_assignment_id and status not in ('done','cancelled');
  if jsonb_array_length(v_unfinished)>0 then return public.assignment_error('unfinished_todos',jsonb_build_object('unfinished',v_unfinished)); end if;
  if not exists(select 1 from public.todos where assignment_id=p_assignment_id) then return public.assignment_error('invalid_transition',jsonb_build_object('assignment',public.assignment_view(v_row))); end if;
  update public.assignments set status='done',closed_at=clock_timestamp(),updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond') where id=p_assignment_id returning * into v_row;
  return jsonb_build_object('ok',true,'assignment',public.assignment_view(v_row));
end $$;

drop function public.assignment_signal();
alter publication supabase_realtime drop table public.assignment_availability;
drop table public.assignment_availability;

-- Backend-only: RLS has no policies, so anon and authenticated subscribers receive no rows.
-- Events carry the old row so Manager can tell a new claim from a lease renewal.
alter table public.assignments replica identity full;
grant select on public.assignments to service_role;
alter publication supabase_realtime add table public.assignments;
