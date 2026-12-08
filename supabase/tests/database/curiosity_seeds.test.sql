begin;
create extension if not exists pgtap with schema extensions;
set search_path = public, extensions;
select plan(60);

select ok(not has_table_privilege('anon', 'public.curiosity_seeds', 'SELECT'), 'anon cannot read seeds');
select ok(not has_table_privilege('authenticated', 'public.curiosity_seeds', 'INSERT'), 'authenticated cannot write seeds');
select ok(has_table_privilege('service_role', 'public.curiosity_seeds', 'SELECT'), 'service role can read seeds');
select ok(not has_function_privilege('anon', 'public.maintain_curiosity_seeds()', 'EXECUTE'), 'anon cannot maintain');
select ok(not has_function_privilege('authenticated', 'public.maintain_curiosity_seeds()', 'EXECUTE'), 'authenticated cannot maintain');
select ok(has_function_privilege('service_role', 'public.maintain_curiosity_seeds()', 'EXECUTE'), 'service role can maintain');
select ok(not has_function_privilege('authenticated', 'public.record_curiosity_probe(uuid,text,text,integer)', 'EXECUTE'), 'authenticated cannot record probes');
select ok(not has_function_privilege('anon', 'public.upsert_owner_mention(text,text)', 'EXECUTE'), 'anon cannot renew seeds');
select ok((select relrowsecurity from pg_class where oid = 'public.curiosity_seeds'::regclass), 'seeds have RLS');
select throws_ok($$insert into public.curiosity_seeds(topic, notes, interest_level) values ('a', '', 0)$$, '23514', null, 'interest floor enforced');
select throws_ok($$insert into public.curiosity_seeds(topic, notes, status) values ('a', '', 'bad')$$, '23514', null, 'status enforced');

insert into public.curiosity_seeds(id, topic, notes, interest_level, pending_annealing, last_delivered_at)
values ('00000000-0000-0000-0000-000000000001', 'anneal', '', 0.1, true, now() - interval '25 hours');
insert into public.curiosity_seeds(id, topic, notes, last_mentioned_at, last_probed_at,
  last_delivered_at, pending_annealing, ignore_count, probe_result_discarded_count)
values ('00000000-0000-0000-0000-000000000002', 'old', '', now() - interval '46 days',
  now() - interval '1 day', now() - interval '1 hour', true, 2, 6);
insert into public.curiosity_seeds(id, topic, notes, ignore_count)
values ('00000000-0000-0000-0000-000000000003', 'ignored', '', 2);
insert into public.curiosity_seeds(id, topic, notes, probe_result_discarded_count)
values ('00000000-0000-0000-0000-000000000004', 'discarded', '', 6);
insert into public.curiosity_seeds(id, topic, notes, last_probed_at)
values ('00000000-0000-0000-0000-000000000005', 'cooldown', '', now() - interval '6 days');
insert into public.curiosity_seeds(id, topic, notes, pending_annealing, last_delivered_at)
values ('00000000-0000-0000-0000-000000000006', 'decay', '', true, now() - interval '25 hours'),
       ('00000000-0000-0000-0000-000000000007', 'pending', '', true, now() - interval '1 hour');
select is((select count(*) from public.maintain_curiosity_seeds() where topic = 'cooldown'), 0::bigint, 'cooldown excludes recent probe');
update public.curiosity_seeds set last_probed_at = now() - interval '8 days' where topic = 'cooldown';
select is((select count(*) from public.maintain_curiosity_seeds() where topic = 'cooldown'), 1::bigint, 'older probe is eligible');
select is((select count(*) from public.maintain_curiosity_seeds() where topic = 'pending'), 0::bigint, 'recent pending delivery excluded');
select is((select interest_level from public.curiosity_seeds where topic = 'anneal'), 0.1::numeric, 'annealing respects floor');
select is((select interest_level from public.curiosity_seeds where topic = 'decay'), 0.7::numeric, 'unanswered interest decays once');
select is((select pending_annealing from public.curiosity_seeds where topic = 'anneal'), false, 'annealing settled once');
select is((select count(*) from public.curiosity_seeds where status = 'retired'), 4::bigint, 'all retirement conditions applied, including the interest floor');
select is((public.upsert_owner_mention('old', 'fresh')).id,'00000000-0000-0000-0000-000000000002'::uuid, 'renewal retains identity');
select is((select status from public.curiosity_seeds where topic = 'old'), 'active', 'renewal reactivates');
select is((select ignore_count + probe_result_discarded_count from public.curiosity_seeds where topic = 'old'), 0, 'renewal clears penalties');
select is((select last_probed_at from public.curiosity_seeds where topic = 'old'), null::timestamptz, 'renewal clears cooldown');
select is((select pending_annealing from public.curiosity_seeds where topic = 'old'), false, 'renewal clears pending');
select is((public.upsert_owner_mention('old', 'more')).interest_level,2.0::numeric, 'active mention increases interest');
select is((select notes from public.curiosity_seeds where topic = 'old'), E'fresh\nmore', 'active mention appends context');
select is((select revision from public.curiosity_seeds where topic = 'old'), 2, 'fresh mentions advance revision');
select ok(public.record_curiosity_probe('00000000-0000-0000-0000-000000000002', 'one', 'discarded', 2), 'first probe recorded');
select is((select revision from public.curiosity_seeds where topic = 'old'), 3, 'successful probe advances revision');
select ok(not public.record_curiosity_probe('00000000-0000-0000-0000-000000000002', 'one', 'discarded', 2), 'stale probe rejected');
update public.curiosity_seeds set explored_angles = array['1','2','3','4','5'] where topic = 'old';
select ok(public.record_curiosity_probe('00000000-0000-0000-0000-000000000002', '6', 'passed', 3), 'passed probe recorded');
select is((select explored_angles from public.curiosity_seeds where topic = 'old'), array['2','3','4','5','6'], 'history keeps latest five');
select ok((select pending_annealing and ignore_count = 1 and probe_result_discarded_count = 0 from public.curiosity_seeds where topic = 'old'), 'passed probe starts pending and resets discards');
select public.clear_pending_annealing();
select is((select pending_annealing from public.curiosity_seeds where topic = 'old'), false, 'new owner input clears pending');
select is((select ignore_count from public.curiosity_seeds where topic = 'old'), 1, 'owner input alone does not mark engagement');
select public.update_curiosity_seed('00000000-0000-0000-0000-000000000002', 'engaged');
select is((select ignore_count from public.curiosity_seeds where topic = 'old'), 0, 'engagement resets ignores');
select is((select interest_level from public.curiosity_seeds where topic = 'old'), 2.5::numeric, 'engagement increases interest');
select public.update_curiosity_seed('00000000-0000-0000-0000-000000000002', 'retired');
select is((select status from public.curiosity_seeds where topic = 'old'), 'retired', 'explicit feedback retires');
insert into public.curiosity_seeds(topic, notes, last_mentioned_at)
select 'pool-' || n, '', now() - n * interval '1 minute' from generate_series(1, 60) n;
select is((select count(*) from public.maintain_curiosity_seeds()), 50::bigint, 'maintenance pool is bounded');
select is((select topic from public.maintain_curiosity_seeds() where topic like 'pool-%' limit 1), 'pool-1', 'maintenance prioritizes recent mentions');
insert into public.curiosity_seeds(id, topic, notes, ignore_count)
values ('00000000-0000-0000-0000-000000000008', 'retire pending', '', 1);
select ok(public.record_curiosity_probe('00000000-0000-0000-0000-000000000008', 'second', 'passed', 0), 'second delivery recorded');
select count(*) from public.maintain_curiosity_seeds();
select is((select status from public.curiosity_seeds where topic = 'retire pending'), 'retired', 'second ignore retires before annealing deadline');
update public.curiosity_seeds set last_delivered_at = now() - interval '25 hours' where topic = 'retire pending';
select count(*) from public.maintain_curiosity_seeds();
select is((select interest_level from public.curiosity_seeds where topic = 'retire pending'), 0.7::numeric, 'retired pending delivery anneals after deadline');
select is((select pending_annealing from public.curiosity_seeds where topic = 'retire pending'), false, 'retired pending delivery settles once');
select count(*) from public.maintain_curiosity_seeds();
select is((select interest_level from public.curiosity_seeds where topic = 'retire pending'), 0.7::numeric, 'retired delivery is not annealed twice');
insert into public.curiosity_seeds(id, topic, notes)
values ('00000000-0000-0000-0000-000000000009', 'reactivated', '');
select public.update_curiosity_seed('00000000-0000-0000-0000-000000000009', 'retired');
select public.upsert_owner_mention('reactivated', 'new');
select ok(not public.record_curiosity_probe('00000000-0000-0000-0000-000000000009', 'stale', 'passed', 0), 'pre-reactivation probe rejected');
select ok(public.record_curiosity_probe('00000000-0000-0000-0000-000000000009', 'fresh', 'passed', 1), 'reactivated seed accepts current revision');
insert into public.curiosity_seeds(id, topic, notes, ignore_count)
values ('00000000-0000-0000-0000-000000000010', 'retired owner input', '', 1);
select public.record_curiosity_probe('00000000-0000-0000-0000-000000000010', 'second', 'passed', 0);
select count(*) from public.maintain_curiosity_seeds();
select is((select status from public.curiosity_seeds where topic = 'retired owner input'), 'retired', 'pending seed retires before owner input');
select public.clear_pending_annealing();
select is((select pending_annealing from public.curiosity_seeds where topic = 'retired owner input'), false, 'owner input clears retired pending delivery');
update public.curiosity_seeds set last_delivered_at = now() - interval '25 hours' where topic = 'retired owner input';
select count(*) from public.maintain_curiosity_seeds();
select is((select interest_level from public.curiosity_seeds where topic = 'retired owner input'), 1.0::numeric, 'owner input prevents retired seed annealing');
select is((public.upsert_owner_mention('Rust', 'a')).id, (public.upsert_owner_mention('  rust. ', 'b')).id, 'normalized topics share one seed');
select is((select count(*) from public.curiosity_seeds where topic_key = 'rust'), 1::bigint, 'one row per normalized topic');
select throws_ok($$insert into public.curiosity_seeds(topic) values ('RUST')$$, '23505', null, 'topic key is unique');
insert into public.curiosity_seeds(topic, notes, interest_level) values ('floored', '', 0.1), ('above floor', '', 0.2);
select public.maintain_curiosity_seeds();
select is((select status from public.curiosity_seeds where topic = 'floored'), 'retired', 'seed at the interest floor retires');
select is((select status from public.curiosity_seeds where topic = 'above floor'), 'active', 'seed above the floor stays active');
insert into public.curiosity_seeds(topic, notes, status, last_mentioned_at) values
  ('stale', '', 'retired', now() - interval '91 days'),
  ('recent retired', '', 'retired', now() - interval '89 days');
select public.purge_curiosity_seeds();
select is((select status from public.curiosity_seeds where topic = 'stale'), 'purged', 'retired seed unmentioned for 90 days is purged');
select is((select status from public.curiosity_seeds where topic = 'recent retired'), 'retired', 'younger retired seed is kept');
select ok(not has_function_privilege('authenticated', 'public.purge_curiosity_seeds()', 'EXECUTE'), 'authenticated cannot purge');
select is((public.upsert_owner_mention('stale', 'back')).status, 'active', 'purged topic is revived by a fresh owner mention');
select is((select count(*) from cron.job where jobname = 'curiosity-seed-purge'), 1::bigint, 'purge job is scheduled');
insert into public.curiosity_seeds(topic, notes, first_mentioned_at) values ('first kept', '', now() - interval '2 days');
select public.upsert_owner_mention('first kept', 'again');
select ok((select first_mentioned_at < now() - interval '1 day' from public.curiosity_seeds where topic = 'first kept'), 'renewal keeps the first mention time');
select * from finish();
rollback;
