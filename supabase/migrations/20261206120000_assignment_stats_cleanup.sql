-- Monthly assignment statistics and cleanup of closed assignments. Period rows are never deleted;
-- cleanup removes only closed assignments already covered by a recorded period.
create extension if not exists pg_cron;

create table public.assignment_stat_periods (
  id bigint generated always as identity primary key,
  period_start timestamptz not null,
  period_end timestamptz not null unique,
  assignments_closed integer not null check (assignments_closed >= 0),
  assignments_cancelled integer not null check (assignments_cancelled >= 0),
  todos_total integer not null check (todos_total >= 0),
  todos_cancelled integer not null check (todos_cancelled >= 0),
  recorded_at timestamptz not null default now(),
  check (period_end >= period_start),
  check (assignments_cancelled <= assignments_closed),
  check (todos_cancelled <= todos_total)
);
alter table public.assignment_stat_periods enable row level security;
revoke all on public.assignment_stat_periods from public, anon, authenticated, service_role;

-- Starts where the last period ended, so runs leave no gap or overlap.
-- shortcut: a close that commits after this run's snapshot but is stamped before period_end is never counted, and cleanup then deletes it; the monthly job makes the window a few seconds, upgrade by locking assignments when closing.
create function public.assignment_stat_record()
returns public.assignment_stat_periods
language plpgsql security definer set search_path = '' as $$
declare v_start timestamptz; v_end timestamptz := now(); v_row public.assignment_stat_periods;
begin
  select max(period_end) into v_start from public.assignment_stat_periods;
  if v_start is null then
    select min(closed_at) into v_start from public.assignments where status in ('done', 'cancelled');
  end if;
  v_start := coalesce(v_start, v_end);
  with closed as (
    select id, status from public.assignments
    where status in ('done', 'cancelled') and closed_at >= v_start and closed_at < v_end
  )
  insert into public.assignment_stat_periods(period_start, period_end, assignments_closed, assignments_cancelled,
    todos_total, todos_cancelled)
  select v_start, v_end, count(*), count(*) filter (where status = 'cancelled'),
    (select count(*) from public.todos t join closed c on c.id = t.assignment_id),
    (select count(*) from public.todos t join closed c on c.id = t.assignment_id where t.status = 'cancelled')
  from closed
  returning * into v_row;
  return v_row;
end $$;

create function public.assignment_cleanup_ids(p_retention_days integer)
returns text[]
language plpgsql stable set search_path = '' as $$
begin
  if p_retention_days is null or p_retention_days < 1 then
    raise exception 'retention_days must be at least 1' using errcode = '22023';
  end if;
  -- A closed prerequisite of unfinished work stays, so that work keeps its dependency record.
  return array(
    select a.id from public.assignments a
    where a.status in ('done', 'cancelled')
      and a.closed_at < now() - make_interval(days => p_retention_days)
      and a.closed_at < (select max(period_end) from public.assignment_stat_periods)
      and not exists (
        select 1 from public.assignment_dependencies d
        join public.assignments dep on dep.id = d.assignment_id
        where d.prerequisite_assignment_id = a.id and dep.status not in ('done', 'cancelled'))
  );
end $$;

create function public.assignment_cleanup_preview(p_retention_days integer)
returns jsonb
language plpgsql stable set search_path = '' as $$
declare v_ids text[] := public.assignment_cleanup_ids(p_retention_days);
begin
  return jsonb_build_object(
    'assignments', cardinality(v_ids),
    'todos', (select count(*) from public.todos where assignment_id = any(v_ids)),
    'dependencies', (select count(*) from public.assignment_dependencies
      where assignment_id = any(v_ids) or prerequisite_assignment_id = any(v_ids)));
end $$;

create function public.assignment_cleanup(p_retention_days integer)
returns jsonb
language plpgsql security definer set search_path = '' as $$
declare v_ids text[] := public.assignment_cleanup_ids(p_retention_days);
  v_counts jsonb := public.assignment_cleanup_preview(p_retention_days);
begin
  delete from public.assignment_dependencies
    where assignment_id = any(v_ids) or prerequisite_assignment_id = any(v_ids);
  delete from public.todos where assignment_id = any(v_ids);
  delete from public.assignments where id = any(v_ids);
  return v_counts;
end $$;

revoke all on function public.assignment_stat_record() from public, anon, authenticated, service_role;
revoke all on function public.assignment_cleanup_ids(integer) from public, anon, authenticated, service_role;
revoke all on function public.assignment_cleanup_preview(integer) from public, anon, authenticated, service_role;
revoke all on function public.assignment_cleanup(integer) from public, anon, authenticated, service_role;

select cron.schedule('assignment-stat-record', '0 0 1 * *', 'select public.assignment_stat_record()');
select cron.schedule('assignment-cleanup', '0 3 * * *', 'select public.assignment_cleanup(30)');
