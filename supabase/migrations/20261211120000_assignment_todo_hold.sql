-- A worker may hold its open TODO while it waits for the Manager. held_for is the one marker of a hold:
-- it names what is awaited, and null means not held. The TODO stays in_progress and blocker stays for
-- blocked work only. A runtime or lease block leaves the marker, so the Manager still sees the hold.
alter table public.todos add column held_for text
  check (held_for is null or public.assignment_nonblank(held_for));

-- A held report passes what it awaits as p_blocker; a later completed or blocked report ends the hold.
create or replace function public.assignment_record_todo_result_owned(p_project text,p_assignment_id text,
  p_claimed_at timestamptz,p_position integer,p_expected_updated_at timestamptz,p_outcome text,p_summary text,
  p_evidence text[],p_blocker text default null)
returns jsonb language plpgsql security definer set search_path='' as $$
declare v_row public.assignments; v_todo public.todos; v_error jsonb;
begin
  if not public.assignment_valid_target(p_project,p_assignment_id) or p_position is null or p_position<1
    or p_expected_updated_at is null or not isfinite(p_expected_updated_at)
    or p_outcome is null or p_outcome not in ('completed','blocked','held')
    or not public.assignment_nonblank(p_summary) or not public.assignment_valid_text_array(p_evidence,true)
    or (p_outcome='completed' and p_blocker is not null)
    or (p_outcome<>'completed' and not public.assignment_nonblank(p_blocker)) then
    return public.assignment_error('invalid_input');
  end if;
  select * into v_row from public.assignments where project=p_project and id=p_assignment_id for update;
  if not found then return public.assignment_error('not_found'); end if;
  v_error:=public.assignment_execution_error(v_row,p_claimed_at); if v_error is not null then return v_error; end if;
  select * into v_todo from public.todos where assignment_id=p_assignment_id and position=p_position;
  if not found then return public.assignment_error('not_found'); end if;
  if v_todo.updated_at<>p_expected_updated_at then return public.assignment_error('stale_update',jsonb_build_object('todo',to_jsonb(v_todo))); end if;
  if v_todo.status<>'in_progress' then return public.assignment_error('invalid_transition',jsonb_build_object('todo',to_jsonb(v_todo))); end if;
  update public.todos set
    status=case p_outcome when 'completed' then 'done' when 'blocked' then 'blocked' else 'in_progress' end,
    outcome=p_summary,evidence=p_evidence,
    blocker=case when p_outcome='blocked' then p_blocker end,
    held_for=case when p_outcome='held' then p_blocker end,
    updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond')
    where assignment_id=p_assignment_id and position=p_position returning * into v_todo;
  if p_outcome='blocked' then
    update public.assignments set status='blocked',blocker=p_blocker,updated_at=greatest(clock_timestamp(),updated_at+interval '1 microsecond') where id=p_assignment_id returning * into v_row;
  end if;
  return jsonb_build_object('ok',true,'assignment',public.assignment_view(v_row),'todo',to_jsonb(v_todo));
end $$;
