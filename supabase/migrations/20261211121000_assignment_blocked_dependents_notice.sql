-- A block mails the Manager the direct dependents still waiting on the blocked assignment, in its claim
-- conversation. Reuses the lifecycle message template and the mail path of the lifecycle scan.
create function public.assignment_notify_dependents_blocked()
returns trigger language plpgsql security definer set search_path='' as $$
declare v_settings jsonb; v_dependents text[]; v_notice jsonb; v_list text;
begin
  if new.claimed_by is null or new.claim_conversation_id is null then return new; end if;
  select value into v_settings from public.assignment_settings;
  if not found then return new; end if;
  select array_agg(d.assignment_id order by d.assignment_id) into v_dependents
    from public.assignment_dependencies d join public.assignments a on a.id = d.assignment_id
    where d.prerequisite_assignment_id = new.id and a.status in ('active','blocked');
  if v_dependents is null then return new; end if;
  -- Each notice is its own subtransaction: a mail failure never undoes the block.
  begin
    v_list := array_to_string(v_dependents, ', ');
    v_notice := public.assignment_fill(v_settings->'messages'->'dependents_blocked_notice', new);
    perform public.agent_mail_store(new.claimed_by, v_settings->'roles'->>'manager', new.claim_conversation_id,
      'chat', jsonb_build_object('project', new.project,
        'objective', replace(v_notice->>'objective', '{dependents}', v_list),
        'body', replace(v_notice->>'body', '{dependents}', v_list)),
      null, null, 'queue');
  exception when others then
    raise warning 'dependents notice for assignment % failed: %', new.id, sqlerrm;
  end;
  return new;
end $$;

create trigger assignment_notify_dependents_blocked after update of status on public.assignments
  for each row when (new.status = 'blocked' and old.status is distinct from 'blocked')
  execute function public.assignment_notify_dependents_blocked();

revoke all on function public.assignment_notify_dependents_blocked()
  from public, anon, authenticated, service_role;
