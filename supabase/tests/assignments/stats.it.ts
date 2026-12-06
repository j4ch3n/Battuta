import assert from "node:assert/strict";
import { rpc, withDatabaseTest } from "./helpers.ts";

Deno.test("each run starts where the previous period ended", () =>
  withDatabaseTest(async (sql) => {
    const [first] = await sql`select * from public.assignment_stat_record()`;
    const [second] = await sql`select * from public.assignment_stat_record()`;
    assert.equal(new Date(second.period_start).getTime(), new Date(first.period_end).getTime());
    assert.ok(new Date(second.period_end) > new Date(second.period_start));
  }),
);

Deno.test("a period counts the assignments and todos closed inside it", () =>
  withDatabaseTest(async (sql, project) => {
    const created = await rpc(sql, "assignment_create", [project, "Stats", ["one", "two"]]);
    await sql`update public.assignments set status='cancelled', closed_at=now() where id=${created.assignment.id}`;
    await sql`update public.todos set status='cancelled' where assignment_id=${created.assignment.id} and position=2`;
    const [row] = await sql`select * from public.assignment_stat_record()`;
    const [expected] = await sql`
      select count(*)::int as closed, count(*) filter (where status='cancelled')::int as cancelled
      from public.assignments
      where status in ('done','cancelled') and closed_at >= ${row.period_start} and closed_at < ${row.period_end}`;
    assert.equal(row.assignments_closed, expected.closed);
    assert.equal(row.assignments_cancelled, expected.cancelled);
    assert.ok(row.assignments_cancelled >= 1);
    assert.ok(row.todos_cancelled >= 1);
    assert.ok(row.todos_total >= 2);
  }),
);

Deno.test(
  "cleanup deletes old recorded closed work and keeps prerequisites of unfinished work",
  () =>
    withDatabaseTest(async (sql, project) => {
      const old = await rpc(sql, "assignment_create", [project, "Old prerequisite", ["Step"]]);
      await sql`update public.assignments set status='done', closed_at=now() - interval '40 days' where id=${old.assignment.id}`;
      const stale = await rpc(sql, "assignment_create", [project, "Stale", ["Step", "Again"]]);
      await sql`update public.assignments set status='cancelled', closed_at=now() - interval '40 days' where id=${stale.assignment.id}`;
      const active = await rpc(sql, "assignment_create", [project, "Active", ["Step"]]);
      await sql`insert into public.assignment_dependencies(assignment_id, prerequisite_assignment_id)
      values (${active.assignment.id}, ${old.assignment.id})`;
      await sql`select * from public.assignment_stat_record()`;

      const [preview] = await sql`select public.assignment_cleanup_preview(30) as result`;
      const [deleted] = await sql`select public.assignment_cleanup(30) as result`;
      assert.deepEqual(deleted.result, preview.result);
      assert.ok(deleted.result.assignments >= 1);

      const [{ stale_rows }] =
        await sql`select count(*)::int as stale_rows from public.assignments where id=${stale.assignment.id}`;
      const [{ stale_todos }] =
        await sql`select count(*)::int as stale_todos from public.todos where assignment_id=${stale.assignment.id}`;
      const [{ kept }] =
        await sql`select count(*)::int as kept from public.assignments where id in (${old.assignment.id}, ${active.assignment.id})`;
      assert.equal(stale_rows, 0);
      assert.equal(stale_todos, 0);
      assert.equal(kept, 2);
    }),
);

Deno.test("cleanup rejects a retention below one day", () =>
  withDatabaseTest(async (sql) => {
    await assert.rejects(
      sql`select public.assignment_cleanup(0)`,
      /retention_days must be at least 1/,
    );
  }),
);
