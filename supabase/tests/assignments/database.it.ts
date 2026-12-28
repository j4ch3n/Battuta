import assert from "node:assert/strict";
import type postgres from "postgres";
import { rpc, withDatabaseTest } from "./helpers.ts";

const blankText = [
  "\t",
  "\n",
  "\r\n",
  "\v",
  "\f",
  "\u00a0",
  "\u1680",
  "\u2000",
  "\u2001",
  "\u2002",
  "\u2003",
  "\u2004",
  "\u2005",
  "\u2006",
  "\u2007",
  "\u2008",
  "\u2009",
  "\u200a",
  "\u2028",
  "\u2029",
  "\u202f",
  "\u205f",
  "\u3000",
  "\ufeff",
];

async function waitForParentLock(sql: postgres.Sql, tx: postgres.TransactionSql) {
  const [{ pid }] = await tx`select pg_backend_pid() as pid`;
  for (let n = 0; n < 1000; n++) {
    const [{ blocked }] =
      await sql`select exists(select 1 from pg_stat_activity where ${pid} = any(pg_blocking_pids(pid))) as blocked`;
    if (blocked) return;
  }
  throw new Error("Competing mutation did not wait for the parent lock");
}

Deno.test(
  "explicit identity validates Unicode text and rejects partial plans without publication",
  () =>
    withDatabaseTest(async (sql, project) => {
      for (const text of blankText) {
        for (const args of [
          [text, "Goal", ["Step"], "", []],
          [project, text, ["Step"], "", []],
          [project, "Goal", ["Keep", text], "", []],
        ]) {
          assert.equal((await rpc(sql, "assignment_create", args)).code, "invalid_input");
        }
      }
      for (const batch of [null, [], [null], ["One", null], [["Nested"]]]) {
        assert.equal(
          (await rpc(sql, "assignment_create", [project, "Goal", batch, "", []])).code,
          "invalid_input",
        );
      }
      for (const dependencies of [null, [null], ["bad"], [["12345678"]]]) {
        assert.equal(
          (await rpc(sql, "assignment_create", [project, "Goal", ["Step"], "", dependencies])).code,
          "invalid_input",
        );
      }
      const [nonstandard] =
        await sql`select public.assignment_create(${project},'Goal','[0:0]={Step}'::text[],'coder','','{}'::text[]) as result`;
      assert.equal(nonstandard.result.code, "invalid_input");
      assert.deepEqual((await rpc(sql, "assignment_list", [project, null])).assignments, []);
      const a = (
        await rpc(sql, "assignment_create", [project, "Goal", ["Keep"], "No publishing", []])
      ).assignment;
      assert.match(a.id, /^[0-9a-f]{8}$/);
      assert.equal(
        (await rpc(sql, "assignment_get", [project, a.id])).assignment.constraints,
        "No publishing",
      );
      assert.equal(
        (await rpc(sql, "assignment_get", [project + "-wrong", a.id])).code,
        "not_found",
      );
      for (const bad of ["", ".hidden", "a/b", "a\\b", "a\nb", "  "]) {
        assert.equal(
          (await rpc(sql, "assignment_create", [bad, "Goal", ["Step"], "", []])).code,
          "invalid_input",
        );
      }
      for (const id of ["bad", crypto.randomUUID(), "ABCDEF12"])
        assert.equal((await rpc(sql, "assignment_get", [project, id])).code, "invalid_input");
      await assert.rejects(sql`update public.assignments set goal=${"\t\n"} where id=${a.id}`, {
        code: "23514",
      });
      await assert.rejects(
        sql`update public.todos set description=${"\ufeff"} where assignment_id=${a.id}`,
        { code: "23514" },
      );
    }),
);

Deno.test("cross-project prerequisites and global listing preserve exact scoped targets", () =>
  withDatabaseTest(async (sql, project) => {
    await withDatabaseTest(async (other, secondProject) => {
      const a = (await rpc(sql, "assignment_create", [project, "First", ["A"], "", []])).assignment;
      const b = (
        await rpc(other, "assignment_create", [secondProject, "Second", ["B"], "", [a.id]])
      ).assignment;
      assert.deepEqual(b.dependencies, [{ assignment_id: a.id, project, status: "active" }]);
      assert.equal((await rpc(sql, "assignment_get", [project, b.id])).code, "not_found");
      const global = (await rpc(sql, "assignment_list", [null, "active"])).assignments;
      assert.ok(global.some((row) => row.id === a.id));
      assert.ok(global.some((row) => row.id === b.id));
      assert.deepEqual(
        (await rpc(sql, "assignment_list", [project, "active"])).assignments.map((a) => a.id),
        [a.id],
      );
    });
  }),
);

Deno.test("Manager edits only unfinished nonexecuting work with exact update tokens", () =>
  withDatabaseTest(async (sql, project) => {
    const created = await rpc(sql, "assignment_create", [project, "Goal", ["Keep"], "", []]);
    const id = created.assignment.id,
      before = created.todos[0];
    for (const description of blankText)
      assert.equal(
        (
          await rpc(sql, "assignment_update_todo", [
            project,
            id,
            1,
            before.updated_at,
            description,
            null,
          ])
        ).code,
        "invalid_input",
      );
    for (const status of ["done", "todo", "in_progress", "blocked"])
      assert.equal(
        (
          await rpc(sql, "assignment_update_todo", [
            project,
            id,
            1,
            before.updated_at,
            null,
            status,
          ])
        ).code,
        "invalid_input",
      );
    const edited = await rpc(sql, "assignment_update_todo", [
      project,
      id,
      1,
      before.updated_at,
      "Edited",
      null,
    ]);
    assert.notEqual(edited.todo.updated_at, before.updated_at);
    assert.equal(
      (
        await rpc(sql, "assignment_update_todo", [
          project,
          id,
          1,
          before.updated_at,
          "Overwrite",
          null,
        ])
      ).code,
      "stale_update",
    );
    await rpc(sql, "assignment_claim", [project, id]);
    assert.equal(
      (
        await rpc(sql, "assignment_update_todo", [
          project,
          id,
          1,
          edited.todo.updated_at,
          "Changed",
          null,
        ])
      ).code,
      "invalid_transition",
    );
    assert.equal(
      (await rpc(sql, "assignment_append_todos", [project, id, ["Late"]])).code,
      "invalid_transition",
    );
  }),
);

Deno.test("append batches are atomic and concurrent positions remain consecutive", () =>
  withDatabaseTest(async (sql, project) => {
    const a = (await rpc(sql, "assignment_create", [project, "Goal", ["Initial"], "", []]))
      .assignment;
    for (const description of blankText) {
      assert.equal(
        (
          await rpc(sql, "assignment_append_todos", [
            project,
            a.id,
            ["Must not persist", description],
          ])
        ).code,
        "invalid_input",
      );
      assert.equal((await rpc(sql, "assignment_get", [project, a.id])).todos.length, 1);
    }
    await Promise.all(
      Array.from({ length: 8 }, () =>
        rpc(sql, "assignment_append_todos", [project, a.id, ["A", "B"]]),
      ),
    );
    assert.deepEqual(
      (await rpc(sql, "assignment_get", [project, a.id])).todos.map((t) => t.position),
      Array.from({ length: 17 }, (_, i) => i + 1),
    );
  }),
);

Deno.test(
  "claim execution rejects invalid reports and stale item versions without losing evidence",
  () =>
    withDatabaseTest(async (sql, project) => {
      const a = (await rpc(sql, "assignment_create", [project, "Goal", ["One"], "", []]))
        .assignment;
      const claim = await rpc(sql, "assignment_claim", [project, a.id]);
      const token = claim.assignment.claimed_at;
      const started = await rpc(sql, "assignment_start_todo", [
        project,
        a.id,
        token,
        1,
        claim.todos[0].updated_at,
      ]);
      for (const [outcome, summary, evidence, blocker] of [
        ["completed", " ", [], null],
        ["blocked", "Blocked", [], null],
        ["completed", "Done", [], "Unexpected"],
        ["completed", "Done", [" "], null],
        ["completed", "Done", [null], null],
        ["completed", "Done", [["Nested"]], null],
      ]) {
        assert.equal(
          (
            await rpc(sql, "assignment_record_todo_result", [
              project,
              a.id,
              token,
              1,
              started.todo.updated_at,
              outcome,
              summary,
              evidence,
              blocker,
            ])
          ).code,
          "invalid_input",
        );
      }
      assert.equal(
        (
          await rpc(sql, "assignment_start_todo", [
            project,
            a.id,
            token,
            1,
            claim.todos[0].updated_at,
          ])
        ).code,
        "stale_update",
      );
      const done = await rpc(sql, "assignment_record_todo_result", [
        project,
        a.id,
        token,
        1,
        started.todo.updated_at,
        "completed",
        "Verified",
        ["proof"],
        null,
      ]);
      assert.equal(
        (
          await rpc(sql, "assignment_record_todo_result", [
            project,
            a.id,
            token,
            1,
            started.todo.updated_at,
            "completed",
            "Other",
            [],
            null,
          ])
        ).code,
        "stale_update",
      );
      await rpc(sql, "assignment_close", [project, a.id, "cancelled"]);
      const detail = await rpc(sql, "assignment_get", [project, a.id]);
      assert.deepEqual(detail.todos, [done.todo]);
      assert.equal(
        (await rpc(sql, "assignment_finish", [project, a.id, token])).code,
        "stale_claim",
      );
      assert.equal(
        (await rpc(sql, "assignment_append_todos", [project, a.id, ["Later"]])).code,
        "assignment_closed",
      );
      assert.equal(
        (
          await rpc(sql, "assignment_update_todo", [
            project,
            a.id,
            1,
            done.todo.updated_at,
            null,
            "cancelled",
          ])
        ).code,
        "assignment_closed",
      );
    }),
);

Deno.test("runtime blockers preserve explanations and terminal cancellation is idempotent", () =>
  withDatabaseTest(async (sql, project) => {
    for (const start of [false, true]) {
      const a = (await rpc(sql, "assignment_create", [project, "Goal", ["One"], "", []]))
        .assignment;
      const claim = await rpc(sql, "assignment_claim", [project, a.id]);
      const token = claim.assignment.claimed_at;
      if (start)
        await rpc(sql, "assignment_start_todo", [
          project,
          a.id,
          token,
          1,
          claim.todos[0].updated_at,
        ]);
      const blocked = await rpc(sql, "assignment_block", [project, a.id, token, "Provider failed"]);
      assert.equal(blocked.assignment.blocker, "Provider failed");
      assert.deepEqual(
        (await rpc(sql, "assignment_block", [project, a.id, token, "Provider failed"])).assignment,
        blocked.assignment,
      );
      assert.equal(
        (await rpc(sql, "assignment_block", [project, a.id, token, "Different"])).code,
        "stale_claim",
      );
      assert.equal(
        (await rpc(sql, "assignment_get", [project, a.id])).todos[0].status,
        start ? "blocked" : "todo",
      );
      const cancelled = await rpc(sql, "assignment_close", [project, a.id, "cancelled"]);
      assert.equal(cancelled.assignment.blocker, "Provider failed");
      assert.deepEqual(
        (await rpc(sql, "assignment_close", [project, a.id, "cancelled"])).assignment,
        cancelled.assignment,
      );
    }
  }),
);

Deno.test("all-cancelled or empty plans cannot be claimed", () =>
  withDatabaseTest(async (sql, project) => {
    const created = await rpc(sql, "assignment_create", [project, "Goal", ["One"], "", []]);
    await rpc(sql, "assignment_update_todo", [
      project,
      created.assignment.id,
      1,
      created.todos[0].updated_at,
      null,
      "cancelled",
    ]);
    assert.equal(
      (await rpc(sql, "assignment_claim", [project, created.assignment.id])).reason,
      "no_executable_todos",
    );
    await sql`insert into public.assignments(id,project,goal,worker_type) values('aabbccdd',${project},'Empty','coder')`;
    assert.equal(
      (await rpc(sql, "assignment_claim", [project, "aabbccdd"])).reason,
      "no_executable_todos",
    );
  }),
);

Deno.test(
  "notes expose a host-neutral reference, preserve old paths and freeze terminal assignments",
  () =>
    withDatabaseTest(async (sql, project) => {
      const a = (await rpc(sql, "assignment_create", [project, "Goal", ["Step"], "", []]))
        .assignment;
      assert.equal(
        (await rpc(sql, "assignment_locate_notes", [project, a.id])).code,
        "notes_unprepared",
      );
      const prepared = await rpc(sql, "assignment_prepare_notes", [project, a.id]);
      assert.equal(prepared.notes_ref, `${project}/work/${a.id}/note.md`);
      assert.deepEqual(await rpc(sql, "assignment_prepare_notes", [project, a.id]), prepared);
      const claim = await rpc(sql, "assignment_claim", [project, a.id]);
      assert.equal((await rpc(sql, "assignment_locate_notes", [project, a.id])).editable, true);
      await rpc(sql, "assignment_block", [project, a.id, claim.assignment.claimed_at, "Blocked"]);
      assert.equal((await rpc(sql, "assignment_locate_notes", [project, a.id])).editable, true);
      const legacy = `/old-host/.battuta/projects/${project}/work/${a.id}/note.md`;
      await sql`update public.assignments set notes_path=${legacy} where id=${a.id}`;
      const relocated = await rpc(sql, "assignment_prepare_notes", [project, a.id]);
      assert.equal(relocated.assignment.notes_path, legacy);
      assert.equal(relocated.notes_ref, prepared.notes_ref);
      await rpc(sql, "assignment_close", [project, a.id, "cancelled"]);
      for (const operation of ["assignment_locate_notes", "assignment_prepare_notes"]) {
        const frozen = await rpc(sql, operation, [project, a.id]);
        assert.equal(frozen.editable, false);
        assert.equal(frozen.notes_ref, prepared.notes_ref);
      }
    }),
);

Deno.test("append versus claim observes both serialized orderings", () =>
  withDatabaseTest(async (sql, project) => {
    for (const first of ["append", "claim"]) {
      const a = (await rpc(sql, "assignment_create", [project, "Race", ["Initial"], "", []]))
        .assignment;
      let pending: ReturnType<typeof rpc> | undefined;
      await sql.begin(async (tx) => {
        if (first === "append") {
          await rpc(tx, "assignment_append_todos", [project, a.id, ["Added"]]);
          pending = rpc(sql, "assignment_claim", [project, a.id]);
        } else {
          await rpc(tx, "assignment_claim", [project, a.id]);
          pending = rpc(sql, "assignment_append_todos", [project, a.id, ["Added"]]);
        }
        await waitForParentLock(sql, tx);
      });
      const result = await pending!;
      assert.equal(result.ok, first === "append");
      assert.equal(
        (await rpc(sql, "assignment_get", [project, a.id])).todos.length,
        first === "append" ? 2 : 1,
      );
    }
  }),
);

Deno.test("result and finish race cancellation on the same parent lock", () =>
  withDatabaseTest(async (sql, project) => {
    for (const operation of ["result", "finish"])
      for (const cancelFirst of [false, true]) {
        const a = (await rpc(sql, "assignment_create", [project, "Race", ["Step"], "", []]))
          .assignment;
        const claim = await rpc(sql, "assignment_claim", [project, a.id]);
        const token = claim.assignment.claimed_at;
        const started = await rpc(sql, "assignment_start_todo", [
          project,
          a.id,
          token,
          1,
          claim.todos[0].updated_at,
        ]);
        const writeArgs = [
          project,
          a.id,
          token,
          1,
          started.todo.updated_at,
          "completed",
          "Proof",
          [],
          null,
        ];
        if (operation === "finish") await rpc(sql, "assignment_record_todo_result", writeArgs);
        const name = operation === "result" ? "assignment_record_todo_result" : "assignment_finish";
        const args = operation === "result" ? writeArgs : [project, a.id, token];
        let pending: ReturnType<typeof rpc> | undefined;
        await sql.begin(async (tx) => {
          if (cancelFirst) {
            await rpc(tx, "assignment_close", [project, a.id, "cancelled"]);
            pending = rpc(sql, name, args);
          } else {
            await rpc(tx, name, args);
            pending = rpc(sql, "assignment_close", [project, a.id, "cancelled"]);
          }
          await waitForParentLock(sql, tx);
        });
        const result = await pending!;
        assert.equal(result.ok, !cancelFirst && operation === "result");
        assert.equal(
          (await rpc(sql, "assignment_get", [project, a.id])).assignment.status,
          !cancelFirst && operation === "finish" ? "done" : "cancelled",
        );
      }
  }),
);

Deno.test("reactivation serializes against obsolete execution writes", () =>
  withDatabaseTest(async (sql, project) => {
    for (const reactivateFirst of [false, true]) {
      const a = (await rpc(sql, "assignment_create", [project, "Race", ["Step"], "", []]))
        .assignment;
      const claim = await rpc(sql, "assignment_claim", [project, a.id]);
      const token = claim.assignment.claimed_at;
      await rpc(sql, "assignment_block", [project, a.id, token, "Missing input"]);
      let pending: ReturnType<typeof rpc> | undefined;
      await sql.begin(async (tx) => {
        if (reactivateFirst) {
          await rpc(tx, "assignment_reactivate", [project, a.id]);
          pending = rpc(sql, "assignment_block", [project, a.id, token, "Late error"]);
        } else {
          assert.equal(
            (await rpc(tx, "assignment_block", [project, a.id, token, "Late error"])).code,
            "stale_claim",
          );
          pending = rpc(sql, "assignment_reactivate", [project, a.id]);
        }
        await waitForParentLock(sql, tx);
      });
      assert.equal((await pending!).ok, !reactivateFirst);
      assert.equal((await rpc(sql, "assignment_get", [project, a.id])).assignment.status, "active");
    }
  }),
);

Deno.test("complete large reads and collision retries never overwrite existing records", () =>
  withDatabaseTest(async (sql, project) => {
    const created = await rpc(sql, "assignment_create", [project, "Large", ["Initial"], "", []]);
    await sql`insert into public.todos(assignment_id,position,description) select ${created.assignment.id},n,'Step '||n from generate_series(1001,2,-1) n`;
    assert.deepEqual(
      (await rpc(sql, "assignment_get", [project, created.assignment.id])).todos.map(
        (t) => t.position,
      ),
      Array.from({ length: 1001 }, (_, i) => i + 1),
    );
    await sql`update public.assignments set created_at='2026-01-01' where id=${created.assignment.id}`;
    await sql`insert into public.assignments(id,project,goal,status,closed_at,created_at,worker_type) select left(md5(${project}||n),8),${project},'History','done',now(),'2026-01-01'::timestamptz,'coder' from generate_series(1,1000) n`;
    const rows = (await rpc(sql, "assignment_list", [project, null])).assignments;
    assert.equal(rows.length, 1001);
    assert.deepEqual(
      rows.map((a) => a.id),
      rows
        .map((a) => a.id)
        .sort()
        .reverse(),
    );
    const rollback = new Error("test rollback");
    await assert.rejects(
      sql.begin(async (tx) => {
        await tx`insert into public.assignments(id,project,goal,status,closed_at,worker_type) values('1234abcd',${project},'Preserve','done',now(),'coder')`;
        await tx`create temporary sequence assignment_test_ids`;
        await tx.unsafe(
          `create function pg_temp.assignment_test_uuid() returns uuid language sql as $$ select case when nextval('pg_temp.assignment_test_ids')=1 then '1234abcd-0000-4000-8000-000000000000'::uuid else 'abcd1234-0000-4000-8000-000000000000'::uuid end $$`,
        );
        const [{ definition }] =
          await tx`select pg_get_functiondef('public.assignment_create_plan(text,text,text[],text,text[],text)'::regprocedure) as definition`;
        await tx.unsafe(definition.replace("gen_random_uuid()", "pg_temp.assignment_test_uuid()"));
        assert.equal(
          (await rpc(tx, "assignment_create", [project, "Fresh", ["Step"], "", []])).assignment.id,
          "abcd1234",
        );
        assert.equal(
          (await rpc(tx, "assignment_get", [project, "1234abcd"])).assignment.goal,
          "Preserve",
        );
        await tx.unsafe(
          `create or replace function pg_temp.assignment_test_uuid() returns uuid language sql as $$ select '1234abcd-0000-4000-8000-000000000000'::uuid $$`,
        );
        assert.equal(
          (await rpc(tx, "assignment_create", [project, "Never saved", ["Step"], "", []])).code,
          "id_exhausted",
        );
        throw rollback;
      }),
      (error) => error === rollback,
    );
  }),
);

Deno.test("earlier notes list each finished note-taking ancestor once, nearest first", () =>
  withDatabaseTest(async (sql, project) => {
    await withDatabaseTest(async (other, secondProject) => {
      const create = async (db: postgres.Sql, p: string, goal: string, deps: string[]) =>
        (await rpc(db, "assignment_create", [p, goal, ["Step"], "", deps])).assignment;
      const finishWithNotes = async (db: postgres.Sql, p: string, id: string, notes = true) => {
        const claim = await rpc(db, "assignment_claim", [p, id]);
        const token = claim.assignment.claimed_at;
        const started = await rpc(db, "assignment_start_todo", [
          p,
          id,
          token,
          1,
          claim.todos[0].updated_at,
        ]);
        await rpc(db, "assignment_record_todo_result", [
          p,
          id,
          token,
          1,
          started.todo.updated_at,
          "completed",
          "Done",
          [],
          null,
        ]);
        if (notes) await rpc(db, "assignment_prepare_notes", [p, id]);
        assert.equal((await rpc(db, "assignment_finish", [p, id, token])).ok, true);
      };
      const a = await create(sql, project, "Root", []);
      await finishWithNotes(sql, project, a.id);
      const b1 = await create(sql, project, "Left", [a.id]);
      const b2 = await create(sql, project, "Right", [a.id]);
      await finishWithNotes(sql, project, b1.id);
      await rpc(sql, "assignment_close", [project, b2.id, "cancelled"]);
      const x = await create(other, secondProject, "Elsewhere", []);
      await finishWithNotes(other, secondProject, x.id);
      const c = await create(sql, project, "Tip", [b1.id, b2.id, x.id]);

      // Distinct creation times (each RPC is its own transaction) make the order independent of id.
      const ids = [a.id, b1.id, b2.id, c.id];
      const [{ n }] =
        await sql`select count(distinct created_at)::int as n from public.assignments where id = any(${ids})`;
      assert.equal(n, ids.length);

      const earlier = (await rpc(sql, "assignment_earlier_notes", [project, c.id])).earlier_notes;
      assert.deepEqual(
        earlier.map((e: { assignment_id: string }) => e.assignment_id),
        [x.id, b1.id, a.id],
      );
      assert.deepEqual(earlier, [
        { assignment_id: x.id, goal: "Elsewhere", folder: `${secondProject}/work/${x.id}` },
        { assignment_id: b1.id, goal: "Left", folder: `${project}/work/${b1.id}` },
        { assignment_id: a.id, goal: "Root", folder: `${project}/work/${a.id}` },
      ]);
      assert.deepEqual(
        (await rpc(sql, "assignment_earlier_notes", [project, a.id])).earlier_notes,
        [],
      );

      // The only route to an ancestor runs through a skipped link: cancelled, or done without notes.
      for (const skipped of ["cancelled", "no-notes"]) {
        const root = await create(sql, project, `Root ${skipped}`, []);
        await finishWithNotes(sql, project, root.id);
        const mid = await create(sql, project, `Mid ${skipped}`, [root.id]);
        if (skipped === "cancelled")
          await rpc(sql, "assignment_close", [project, mid.id, "cancelled"]);
        else await finishWithNotes(sql, project, mid.id, false);
        const tip = await create(sql, project, `Tip ${skipped}`, [mid.id]);
        assert.deepEqual(
          (await rpc(sql, "assignment_earlier_notes", [project, tip.id])).earlier_notes.map(
            (e: { assignment_id: string }) => e.assignment_id,
          ),
          [root.id],
        );
      }
      assert.equal(
        (await rpc(sql, "assignment_earlier_notes", [project, "zz"])).code,
        "invalid_input",
      );
      assert.equal(
        (await rpc(sql, "assignment_earlier_notes", [project, "aabbccdd"])).code,
        "not_found",
      );
    });
  }),
);

// FIS-293: a closed assignment refuses the most recent claimant of its worker type. Each test uses its own
// worker type so the per-type look-back row cannot leak between tests.
async function rotationAssignments(
  sql: postgres.Sql,
  project: string,
  type: string,
  count: number,
): Promise<string[]> {
  const ids: string[] = [];
  for (let n = 1; n <= count; n++) {
    const a = (await rpc(sql, "assignment_create", [project, `Rotation ${n}`, ["Work"], "", []]))
      .assignment;
    await sql`update public.assignments set worker_type=${type} where id=${a.id}`;
    ids.push(a.id);
  }
  return ids;
}

Deno.test("claim rotation refuses the previous claimant while the assignment is closed", () =>
  withDatabaseTest(async (sql, project) => {
    const type = `coder-${crypto.randomUUID()}`;
    const [first, second, third] = await rotationAssignments(sql, project, type, 3);
    const claim = (worker: string, id: string) =>
      rpc(sql, "assignment_claim", [project, id, worker, type, crypto.randomUUID()]);

    assert.equal((await claim("worker-a", first)).ok, true);
    // The previous claimant is refused while the new assignment is closed; the refusal is the existing shape.
    const refused = await claim("worker-a", second);
    assert.equal(refused.ok, false);
    assert.equal(refused.code, "not_claimable");
    assert.equal(refused.reason, "claimed");
    assert.equal(refused.assignment.status, "active");
    assert.equal(refused.assignment.claimed_by, null);
    // A different worker of the type claims at once.
    const other = await claim("worker-b", second);
    assert.equal(other.ok, true);
    assert.equal(other.assignment.claimed_by, "worker-b");
    // worker-a is eligible again after one intervening claim.
    const again = await claim("worker-a", third);
    assert.equal(again.ok, true);
    assert.equal(again.assignment.claimed_by, "worker-a");
  }),
);

Deno.test("the lifecycle scan opens a waiting assignment for the previous or only worker", () =>
  withDatabaseTest(async (sql, project) => {
    const type = `coder-${crypto.randomUUID()}`;
    const [first, waiting, fresh, blocked] = await rotationAssignments(sql, project, type, 4);
    const claim = (worker: string, id: string) =>
      rpc(sql, "assignment_claim", [project, id, worker, type, crypto.randomUUID()]);
    const isOpen = async (id: string) =>
      (await sql`select claim_open from public.assignments where id=${id}`)[0].claim_open;
    const age = (id: string) =>
      sql`update public.assignments set updated_at=now() - interval '2 minutes' where id=${id}`;
    const scan = () => sql`select public.assignment_lifecycle_scan()`;

    assert.equal((await claim("worker-a", first)).ok, true);
    await age(waiting);
    await age(blocked);
    await sql`update public.todos set status='blocked' where assignment_id=${blocked}`;
    assert.equal((await claim("worker-a", waiting)).reason, "claimed");
    await scan();
    // Ready and unchanged for about a minute: opened. Not ready or too recent: left closed.
    assert.equal(await isOpen(waiting), true);
    assert.equal(await isOpen(blocked), false);
    assert.equal(await isOpen(fresh), false);
    // The previous claimant may now claim the opened assignment.
    assert.equal((await claim("worker-a", waiting)).ok, true);

    // A single-worker type is not stranded: the only worker waits for the scan, then claims.
    const solo = `ml-${crypto.randomUUID()}`;
    const [s1, s2] = await rotationAssignments(sql, project, solo, 2);
    const soloClaim = (id: string) =>
      rpc(sql, "assignment_claim", [project, id, "worker-solo", solo, crypto.randomUUID()]);
    assert.equal((await soloClaim(s1)).ok, true);
    await age(s2);
    assert.equal((await soloClaim(s2)).reason, "claimed");
    await scan();
    assert.equal((await soloClaim(s2)).ok, true);
  }),
);

Deno.test("the claim flag is cleared on claim and reactivation and stays out of the view", () =>
  withDatabaseTest(async (sql, project) => {
    const type = `coder-${crypto.randomUUID()}`;
    const [first, second] = await rotationAssignments(sql, project, type, 2);
    const claim = (worker: string, id: string) =>
      rpc(sql, "assignment_claim", [project, id, worker, type, crypto.randomUUID()]);
    const isOpen = async (id: string) =>
      (await sql`select claim_open from public.assignments where id=${id}`)[0].claim_open;

    assert.equal((await claim("worker-a", first)).ok, true);
    await sql`update public.assignments set claim_open=true where id=${second}`;
    const won = await claim("worker-a", second);
    assert.equal(won.ok, true);
    assert.equal(await isOpen(second), false);
    assert.equal("claim_open" in won.assignment, false);

    // Reactivation closes the assignment again, so the previous claimant (worker-a) is refused.
    await rpc(sql, "assignment_block", [project, second, won.assignment.claimed_at, "Blocked"]);
    await sql`update public.assignments set claim_open=true where id=${second}`;
    const reactivated = await rpc(sql, "assignment_reactivate", [project, second]);
    assert.equal(reactivated.ok, true);
    assert.equal(await isOpen(second), false);
    assert.equal("claim_open" in reactivated.assignment, false);
    assert.equal((await claim("worker-a", second)).reason, "claimed");
  }),
);

Deno.test("the lifecycle scan never opens a not-ready assignment", () =>
  withDatabaseTest(async (sql, project) => {
    const type = `coder-${crypto.randomUUID()}`;
    const [dependent, done] = await rotationAssignments(sql, project, type, 2);
    // dependent waits on a prerequisite that is not done yet.
    await sql`insert into public.assignment_dependencies(assignment_id,prerequisite_assignment_id)
      values(${dependent}, ${done})`;
    await sql`update public.assignments set updated_at=now() - interval '2 minutes' where id=${dependent}`;
    await sql`select public.assignment_lifecycle_scan()`;
    const [{ claim_open }] =
      await sql`select claim_open from public.assignments where id=${dependent}`;
    assert.equal(claim_open, false);
  }),
);
