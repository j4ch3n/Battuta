-- Assignments carry the pages, documents and files their work relies on, in agent mail's sources shape.
-- The assignments Edge Function validates the entries; the database only keeps them as a JSON array.
alter table public.assignments add column sources jsonb not null default '[]'::jsonb
  constraint assignments_sources_array check (jsonb_typeof(sources)='array');

drop function public.assignment_create(text,text,text[],text,text,text[],public.assignment_difficulty);
create function public.assignment_create(p_project text,p_goal text,p_initial_todos text[],
  p_worker_type text,p_constraints text default '',p_depends_on_assignment_ids text[] default '{}',
  p_difficulty public.assignment_difficulty default 'easy',p_sources jsonb default '[]'::jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_result jsonb; v_row public.assignments;
begin
  if p_difficulty is null or p_sources is null or jsonb_typeof(p_sources)<>'array' then
    return public.assignment_error('invalid_input');
  end if;
  v_result:=public.assignment_create_plan(p_project,p_goal,p_initial_todos,p_constraints,p_depends_on_assignment_ids,
    p_worker_type);
  if not (v_result->>'ok')::boolean then return v_result; end if;
  update public.assignments set difficulty=p_difficulty,sources=p_sources
    where id=v_result->'assignment'->>'id' returning * into v_row;
  return public.assignment_detail(v_row);
end $$;

revoke all on function public.assignment_create(text,text,text[],text,text,text[],public.assignment_difficulty,jsonb)
  from public,anon,authenticated,service_role;
grant execute on function public.assignment_create(text,text,text[],text,text,text[],public.assignment_difficulty,jsonb)
  to service_role;
