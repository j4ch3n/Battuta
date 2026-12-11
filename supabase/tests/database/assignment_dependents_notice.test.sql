begin;
create extension if not exists pgtap with schema extensions;
set search_path = public, extensions;
select plan(8);

-- Test-local settings: only the keys the notice reads.
insert into public.assignment_settings(singleton, value) values (true, jsonb_build_object(
  'roles', jsonb_build_object('manager', 'manager'),
  'messages', jsonb_build_object('dependents_blocked_notice', jsonb_build_object(
    'objective', 'Assignment {assignment_id} blocked: {dependents}',
    'body', 'Waiting: {dependents}. Claim {claimed_at}.'))))
on conflict (singleton) do update set value = excluded.value;

-- Prerequisite claimed by a worker, then blocked: a block keeps the claim and its conversation.
insert into public.assignments(id, project, goal, status, blocker, closed_at, claimed_at, lease_expired_at, claimed_by, claim_conversation_id, worker_type)
values ('5a000001', 'battuta-test', 'prerequisite', 'in_process', null, null, now(), now() + interval '10 minutes',
  'coder-test', 'e0000000-0000-0000-0000-000000000001', 'coder'),
  ('5a000002', 'battuta-test', 'active dependent', 'active', null, null, null, null, null, null, 'coder'),
  ('5a000003', 'battuta-test', 'blocked dependent', 'blocked', 'waiting', null, null, null, null, null, 'coder'),
  ('5a000004', 'battuta-test', 'done dependent', 'done', null, now(), null, null, null, null, 'coder');
insert into public.assignment_dependencies(assignment_id, prerequisite_assignment_id) values
  ('5a000002', '5a000001'), ('5a000003', '5a000001'), ('5a000004', '5a000001');

update public.assignments set status = 'blocked', blocker = 'needs input', lease_expired_at = null where id = '5a000001';

select is((select count(*)::integer from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000001'),
  1, 'block mails the Manager once in the claim conversation');
select is((select recipient from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000001'),
  'manager', 'notice goes to the Manager role');
select is((select sender from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000001'),
  'coder-test', 'notice is sent by the blocked worker');
select ok((select content->>'body' from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000001')
  like '%5a000002%5a000003%' and position('5a000004' in (select content->>'body' from public.agent_messages
  where conversation_id = 'e0000000-0000-0000-0000-000000000001')) = 0,
  'lists the active and blocked direct dependents, not the done one');

update public.assignments set blocker = 'still needs input' where id = '5a000001';
select is((select count(*)::integer from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000001'),
  1, 'a blocked assignment updated without a status change mails nothing');

-- Only a done dependent: nothing is waiting, so no notice.
insert into public.assignments(id, project, goal, status, claimed_at, lease_expired_at, claimed_by, claim_conversation_id, worker_type)
values ('5a000005', 'battuta-test', 'prerequisite', 'in_process', now(), now() + interval '10 minutes',
  'coder-test', 'e0000000-0000-0000-0000-000000000002', 'coder');
insert into public.assignments(id, project, goal, status, closed_at, worker_type)
values ('5a000006', 'battuta-test', 'done dependent', 'done', now(), 'coder');
insert into public.assignment_dependencies(assignment_id, prerequisite_assignment_id) values ('5a000006', '5a000005');
update public.assignments set status = 'blocked', blocker = 'needs input', lease_expired_at = null where id = '5a000005';
select is((select count(*)::integer from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000002'),
  0, 'no notice when every dependent is done');

-- A refused mail must not undo the block.
update public.assignment_settings set value = jsonb_set(value, '{roles,manager}', '"bad role!"');
insert into public.assignments(id, project, goal, status, claimed_at, lease_expired_at, claimed_by, claim_conversation_id, worker_type)
values ('5a000007', 'battuta-test', 'prerequisite', 'in_process', now(), now() + interval '10 minutes',
  'coder-test', 'e0000000-0000-0000-0000-000000000003', 'coder');
insert into public.assignments(id, project, goal, status, worker_type)
values ('5a000008', 'battuta-test', 'active dependent', 'active', 'coder');
insert into public.assignment_dependencies(assignment_id, prerequisite_assignment_id) values ('5a000008', '5a000007');
update public.assignments set status = 'blocked', blocker = 'needs input', lease_expired_at = null where id = '5a000007';
select is((select status from public.assignments where id = '5a000007'), 'blocked', 'the block commits when the notice fails');
select is((select count(*)::integer from public.agent_messages where conversation_id = 'e0000000-0000-0000-0000-000000000003'),
  0, 'no notice is stored when the mail is refused');

select * from finish();
rollback;
