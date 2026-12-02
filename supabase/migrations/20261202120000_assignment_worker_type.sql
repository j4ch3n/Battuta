-- Each assignment names the one worker type that may claim it, replacing specialist ability sets.
-- The column stays plain text: the assignments Edge Function validates the allowed types.
alter table public.assignments add column worker_type text;
-- Back-fill only: phone work goes to the influencer, everything else to the coder.
update public.assignments
  set worker_type=case when 'mobile-control'=any(require_abilities) then 'influencer' else 'coder' end;
alter table public.assignments alter column worker_type set not null;

drop function public.assignment_create(text,text,text[],text,text[],text[],public.assignment_difficulty);
drop function public.assignment_claim(text,text,text,text[],uuid);
alter table public.assignments drop column require_abilities;
drop function public.assignment_ability_error(text[]);
drop function public.assignment_ability_catalog();

-- The plan helper now writes the worker type with the row, so no assignment ever exists without one.
drop function public.assignment_create_plan(text,text,text[],text,text[]);
create function public.assignment_create_plan(p_project text,p_goal text,p_initial_todos text[],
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
  perform public.assignment_signal();
  return public.assignment_detail(v_row);
end $$;

create function public.assignment_create(p_project text,p_goal text,p_initial_todos text[],
  p_worker_type text,p_constraints text default '',p_depends_on_assignment_ids text[] default '{}',
  p_difficulty public.assignment_difficulty default 'easy')
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_result jsonb; v_row public.assignments;
begin
  if p_difficulty is null then return public.assignment_error('invalid_input'); end if;
  v_result:=public.assignment_create_plan(p_project,p_goal,p_initial_todos,p_constraints,p_depends_on_assignment_ids,
    p_worker_type);
  if not (v_result->>'ok')::boolean then return v_result; end if;
  update public.assignments set difficulty=p_difficulty
    where id=v_result->'assignment'->>'id' returning * into v_row;
  return public.assignment_detail(v_row);
end $$;

create function public.assignment_claim(p_project text,p_assignment_id text,p_claimed_by text,p_worker_type text,
  p_conversation_id uuid)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_result jsonb; v_lease interval;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id)
    or not public.assignment_nonblank(p_claimed_by) or not public.assignment_nonblank(p_worker_type)
    or p_conversation_id is null then return public.assignment_error('invalid_input'); end if;
  v_lease := public.assignment_lease_duration();
  if v_lease is null then return public.assignment_error('not_configured'); end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  if v_row.worker_type<>p_worker_type then return jsonb_build_object(
    'ok',false,'code','worker_type_mismatch',
    'message','This assignment is for a different worker type. Nothing was claimed.',
    'assignment',public.assignment_view(v_row)); end if;
  v_result:=public.assignment_claim_ready(p_project,p_assignment_id);
  if not (v_result->>'ok')::boolean then return v_result; end if;
  update public.assignments set claimed_by=p_claimed_by,claim_conversation_id=p_conversation_id,
    lease_expired_at=now()+v_lease where id=p_assignment_id returning * into v_row;
  return public.assignment_detail(v_row);
end $$;

revoke all on function public.assignment_create_plan(text,text,text[],text,text[],text)
  from public,anon,authenticated,service_role;
revoke all on function public.assignment_create(text,text,text[],text,text,text[],public.assignment_difficulty),
  public.assignment_claim(text,text,text,text,uuid)
  from public,anon,authenticated,service_role;
grant execute on function public.assignment_create(text,text,text[],text,text,text[],public.assignment_difficulty),
  public.assignment_claim(text,text,text,text,uuid)
  to service_role;
