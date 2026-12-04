-- Finished, note-taking transitive prerequisites of an assignment, nearest-created first.
-- The folder is derived from project and id, never from the stored notes_path.
create function public.assignment_earlier_notes(p_project text,p_assignment_id text)
returns jsonb language plpgsql stable security definer set search_path='' as $$
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) then
    return public.assignment_error('invalid_input');
  end if;
  if not exists(select 1 from public.assignments where project=p_project and id=p_assignment_id) then
    return public.assignment_error('not_found');
  end if;
  return jsonb_build_object('ok',true,'earlier_notes',coalesce((
    with recursive earlier(id) as (
      select prerequisite_assignment_id from public.assignment_dependencies where assignment_id=p_assignment_id
      union
      select d.prerequisite_assignment_id from earlier e
        join public.assignment_dependencies d on d.assignment_id=e.id
    )
    select jsonb_agg(jsonb_build_object('assignment_id',a.id,'goal',a.goal,
        'folder',a.project||'/work/'||a.id) order by a.created_at desc,a.id)
      from earlier e join public.assignments a on a.id=e.id
      where a.status='done' and a.notes_path is not null
  ),'[]'::jsonb));
end $$;
revoke all on function public.assignment_earlier_notes(text,text)
  from public,anon,authenticated,service_role;
grant execute on function public.assignment_earlier_notes(text,text) to service_role;
