create table public.curiosity_seeds (
  id uuid primary key default gen_random_uuid(),
  topic text not null check (length(btrim(topic)) > 0),
  -- Identity for owner mentions; the TypeScript side must not diverge from this expression.
  topic_key text generated always as (
    btrim(regexp_replace(lower(btrim(regexp_replace(normalize(topic, NFKC), '\s+', ' ', 'g'))), '[.,;:!?]+$', ''))
  ) stored check (length(topic_key) > 0),
  notes text not null default '',
  interest_level numeric not null default 1.0 check (interest_level >= 0.1),
  ignore_count integer not null default 0 check (ignore_count >= 0),
  probe_result_discarded_count integer not null default 0 check (probe_result_discarded_count >= 0),
  explored_angles text[] not null default '{}' check (cardinality(explored_angles) <= 5),
  pending_annealing boolean not null default false,
  -- 'purged' rows are kept but hidden from selection; a new owner mention revives them like retired seeds.
  status text not null default 'active' check (status in ('active', 'retired', 'purged')),
  first_mentioned_at timestamptz not null default now(),
  last_mentioned_at timestamptz not null default now(),
  last_probed_at timestamptz,
  last_delivered_at timestamptz,
  revision integer not null default 0,
  check (not pending_annealing or last_delivered_at is not null)
);

create unique index curiosity_seeds_topic_key on public.curiosity_seeds (topic_key);

create index curiosity_seeds_active_cooldown on public.curiosity_seeds (last_probed_at, last_mentioned_at desc)
  where status = 'active';
alter table public.curiosity_seeds enable row level security;
revoke all on public.curiosity_seeds from public, anon, authenticated;
grant all on public.curiosity_seeds to service_role;

create function public.maintain_curiosity_seeds()
returns setof public.curiosity_seeds language plpgsql security definer set search_path = '' as $$
begin
  update public.curiosity_seeds set
    interest_level = greatest(0.1, interest_level * 0.7),
    pending_annealing = false
  where pending_annealing and last_delivered_at <= now() - interval '24 hours';

  update public.curiosity_seeds set status = 'retired'
  where status = 'active' and (last_mentioned_at <= now() - interval '45 days'
    or ignore_count >= 2 or probe_result_discarded_count > 5 or interest_level <= 0.1);

  return query select * from public.curiosity_seeds
  where status = 'active' and (last_probed_at is null or last_probed_at <= now() - interval '7 days')
    and not pending_annealing
  order by last_mentioned_at desc, id limit 50;
end $$;

create function public.upsert_owner_mention(p_topic text, p_notes text)
returns public.curiosity_seeds language plpgsql security definer set search_path = '' as $$
declare v_seed public.curiosity_seeds;
begin
  insert into public.curiosity_seeds (topic, notes) values (p_topic, p_notes)
  on conflict (topic_key) do update set
    notes = concat_ws(E'\n', nullif(public.curiosity_seeds.notes, ''), nullif(excluded.notes, '')),
    interest_level = public.curiosity_seeds.interest_level + 0.5,
    last_mentioned_at = now(),
    revision = public.curiosity_seeds.revision + 1,
    ignore_count = case when public.curiosity_seeds.status in ('retired', 'purged') then 0 else public.curiosity_seeds.ignore_count end,
    probe_result_discarded_count = case when public.curiosity_seeds.status in ('retired', 'purged') then 0 else public.curiosity_seeds.probe_result_discarded_count end,
    pending_annealing = case when public.curiosity_seeds.status in ('retired', 'purged') then false else public.curiosity_seeds.pending_annealing end,
    last_probed_at = case when public.curiosity_seeds.status in ('retired', 'purged') then null else public.curiosity_seeds.last_probed_at end,
    status = 'active'
  returning * into v_seed;
  return v_seed;
end $$;

create function public.record_curiosity_probe(p_id uuid, p_angle text, p_result text, p_expected_revision integer)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_id uuid;
begin
  if p_result is null or p_result not in ('discarded', 'passed') or p_angle is null or btrim(p_angle) = '' then
    raise exception 'invalid curiosity probe';
  end if;
  update public.curiosity_seeds set
    revision = revision + 1,
    last_probed_at = clock_timestamp(),
    last_delivered_at = case when p_result = 'passed' then clock_timestamp() else last_delivered_at end,
    pending_annealing = case when p_result = 'passed' then true else pending_annealing end,
    ignore_count = ignore_count + case when p_result = 'passed' then 1 else 0 end,
    probe_result_discarded_count = case when p_result = 'passed' then 0 else probe_result_discarded_count + 1 end,
    explored_angles = (explored_angles || p_angle)[greatest(1, cardinality(explored_angles) - 3):]
  where id = p_id and status = 'active' and revision = p_expected_revision
  returning id into v_id;
  return v_id is not null;
end $$;

create function public.update_curiosity_seed(p_id uuid, p_feedback text)
returns void language plpgsql security definer set search_path = '' as $$
begin
  if p_feedback is null or p_feedback not in ('engaged', 'retired') then
    raise exception 'invalid curiosity feedback';
  end if;
  update public.curiosity_seeds set
    status = case when p_feedback = 'retired' then 'retired' else status end,
    ignore_count = case when p_feedback = 'engaged' then 0 else ignore_count end,
    interest_level = interest_level + case when p_feedback = 'engaged' then 0.5 else 0 end,
    last_mentioned_at = case when p_feedback = 'engaged' then now() else last_mentioned_at end,
    pending_annealing = case when p_feedback = 'engaged' then false else pending_annealing end
  where id = p_id;
  if not found then raise exception 'curiosity seed not found'; end if;
end $$;

create function public.clear_pending_annealing()
returns void language sql security definer set search_path = '' as $$
  update public.curiosity_seeds set pending_annealing = false where pending_annealing;
$$;

-- Soft purge: retired seeds unmentioned for 90 days are hidden, not deleted.
create function public.purge_curiosity_seeds()
returns integer language sql security definer set search_path = '' as $$
  with purged as (
    update public.curiosity_seeds set status = 'purged'
    where status = 'retired' and last_mentioned_at <= now() - interval '90 days'
    returning id
  ) select count(*)::integer from purged;
$$;

revoke all on function public.purge_curiosity_seeds() from public, anon, authenticated;
grant execute on function public.purge_curiosity_seeds() to service_role;

create extension if not exists pg_cron;
select cron.schedule('curiosity-seed-purge', '30 3 * * *', $$select public.purge_curiosity_seeds()$$);

revoke all on function public.maintain_curiosity_seeds(), public.upsert_owner_mention(text,text),
  public.record_curiosity_probe(uuid,text,text,integer), public.update_curiosity_seed(uuid,text),
  public.clear_pending_annealing() from public, anon, authenticated;
grant execute on function public.maintain_curiosity_seeds(), public.upsert_owner_mention(text,text),
  public.record_curiosity_probe(uuid,text,text,integer), public.update_curiosity_seed(uuid,text),
  public.clear_pending_annealing() to service_role;
