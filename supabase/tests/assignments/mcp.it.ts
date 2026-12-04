import assert from "node:assert/strict";
import { Client, StreamableHTTPClientTransport } from "@modelcontextprotocol/client";
import { localEnv, type Result, withDatabaseTest } from "./helpers.ts";

const endpoint = () => new URL(`${localEnv("SUPABASE_URL")}/functions/v1/assignments`);
async function connect(projectsRoot: string | null = "/client/projects") {
  const client = new Client({ name: "assignment-test", version: "1" });
  await client.connect(
    new StreamableHTTPClientTransport(endpoint(), {
      requestInit: {
        headers: {
          apikey: localEnv("SUPABASE_SECRET_KEY"),
          ...(projectsRoot === null
            ? {}
            : { "X-Battuta-Projects-Root": encodeURIComponent(projectsRoot) }),
        },
      },
    }),
  );
  return client;
}
async function call(client: Client, name: string, args: Record<string, unknown>) {
  const result = await client.callTool({ name, arguments: args });
  return {
    result: result.structuredContent as unknown as Result,
    isError: result.isError,
  };
}

Deno.test("remote MCP authenticates before discovery and exposes shared lifecycle/tools", () =>
  withDatabaseTest(async (sql, project) => {
    for (const apikey of [undefined, "invalid-key"]) {
      const response = await fetch(endpoint(), {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(apikey ? { apikey } : {}),
        },
        body: JSON.stringify({
          jsonrpc: "2.0",
          id: 1,
          method: "initialize",
          params: {},
        }),
      });
      await response.arrayBuffer();
      assert.equal(response.status, 401);
    }
    const cos = await connect("/caller/cos/projects");
    const manager = await connect("/caller/测试 space%2F/projects");
    try {
      const tools = (await cos.listTools()).tools;
      assert.deepEqual(tools.map((t) => t.name).sort(), [
        "append_todos",
        "block_assignment",
        "claim_assignment",
        "close_assignment",
        "create_assignment",
        "finish_assignment",
        "get_assignment",
        "get_lifecycle_settings",
        "list_assignments",
        "locate_notes",
        "prepare_notes",
        "reactivate_assignment",
        "record_todo_result",
        "renew_assignment",
        "start_todo",
        "update_todo",
      ]);
      assert.ok(tools.every((t) => t.inputSchema && t.outputSchema));
      const sources = [
        {
          kind: "doc_cache",
          id: "0123456789abcdef",
          origin: "/home/o/spec.pdf",
          title: "Spec",
        },
        {
          kind: "assignment_file",
          id: "assignment-files/assignments/0a1b2c3d/report.pdf",
          assignment_id: "0a1b2c3d",
        },
      ];
      const invalid = await call(cos, "create_assignment", {
        project,
        goal: "Deliver",
        initial_todos: ["One"],
        worker_type: "coder",
        sources: [
          {
            kind: "assignment_file",
            id: "https://x.test/signed",
            assignment_id: "0a1b2c3d",
          },
        ],
      });
      assert.equal(invalid.isError, true);
      const created = await call(cos, "create_assignment", {
        project,
        goal: "Deliver",
        constraints: "No publishing",
        initial_todos: ["One"],
        worker_type: "coder",
        sources,
      });
      assert.equal(created.result.ok, true);
      assert.deepEqual(created.result.assignment.sources, sources);
      const target = { project, assignment_id: created.result.assignment.id };
      assert.deepEqual(
        (await call(manager, "get_assignment", target)).result.assignment.sources,
        sources,
      );
      assert.deepEqual(
        (await call(manager, "list_assignments", { project })).result.assignments.find(
          (a: { id: string }) => a.id === target.assignment_id,
        )?.sources,
        sources,
      );
      const unconfigured = await connect(null);
      try {
        const refusedNotes = await call(unconfigured, "prepare_notes", target);
        assert.equal(refusedNotes.isError, true);
        assert.equal(refusedNotes.result.ok, false);
        assert.ok(refusedNotes.result.reason);
        assert.equal((await call(unconfigured, "get_assignment", target)).result.ok, true);
        const unprepared = await call(manager, "locate_notes", target);
        assert.equal(unprepared.result.ok, false);
        assert.match(unprepared.result.nextStep ?? "", /prepare_notes/);
      } finally {
        await unconfigured.close();
      }
      const wrong = await call(manager, "get_assignment", {
        ...target,
        project: project + "-wrong",
      });
      assert.equal(wrong.isError, true);
      assert.equal(wrong.result.code, "not_found");
      const appended = await call(manager, "append_todos", {
        ...target,
        descriptions: ["Two"],
      });
      assert.deepEqual(
        appended.result.todos.map((t) => t.position),
        [2],
      );
      const updated = await call(manager, "update_todo", {
        ...target,
        position: 2,
        expected_updated_at: appended.result.todos[0].updated_at,
        description: "Edited",
      });
      assert.equal(updated.result.todo.description, "Edited");
      assert.equal(
        (
          await call(cos, "update_todo", {
            ...target,
            position: 2,
            expected_updated_at: appended.result.todos[0].updated_at,
            status: "cancelled",
          })
        ).result.code,
        "stale_update",
      );
      const claimed_by = "mcp-test-worker";
      const claimed = await call(manager, "claim_assignment", {
        ...target,
        claimed_by,
        worker_type: "coder",
        conversation_id: crypto.randomUUID(),
      });
      const execution = {
        ...target,
        claimed_by,
        claimed_at: claimed.result.assignment.claimed_at,
      };
      assert.equal((await call(manager, "renew_assignment", execution)).isError, false);
      assert.equal(
        (await call(manager, "get_lifecycle_settings", {})).result.settings.lease.duration,
        600,
      );
      const refused = await call(manager, "finish_assignment", execution);
      assert.equal(refused.isError, true);
      assert.deepEqual(
        refused.result.unfinished.map((t) => t.position),
        [1, 2],
      );
      const notes = await call(cos, "prepare_notes", target);
      assert.ok(
        notes.result.nextStep?.includes(
          `/caller/cos/projects/${project}/work/${target.assignment_id}/note.md`,
        ),
      );
      assert.ok(
        (await call(manager, "locate_notes", target)).result.nextStep?.includes(
          `/caller/测试 space%2F/projects/${project}/work/${target.assignment_id}/note.md`,
        ),
      );
      for (const todo of claimed.result.todos) {
        const started = await call(manager, "start_todo", {
          ...execution,
          position: todo.position,
          expected_updated_at: todo.updated_at,
        });
        const result = await call(manager, "record_todo_result", {
          ...execution,
          position: todo.position,
          expected_updated_at: started.result.todo.updated_at,
          outcome: "completed",
          summary: "Verified",
          evidence: ["tests/proof.ts"],
        });
        assert.equal(result.result.todo.status, "done");
        const stale = await call(manager, "record_todo_result", {
          ...execution,
          position: todo.position,
          expected_updated_at: started.result.todo.updated_at,
          outcome: "completed",
          summary: "Different",
          evidence: [],
        });
        assert.equal(stale.result.code, "stale_update");
      }
      assert.equal(
        (await call(manager, "finish_assignment", execution)).result.assignment.status,
        "done",
      );
      assert.match((await call(cos, "locate_notes", target)).result.nextStep ?? "", /read.only/i);
      const next = (
        await call(cos, "create_assignment", {
          project,
          goal: "Large read",
          initial_todos: ["First"],
          worker_type: "coder",
        })
      ).result.assignment;
      assert.deepEqual(next.sources, []);
      await sql`insert into public.todos(assignment_id,position,description) select ${next.id},n,'Step' from generate_series(1001,2,-1)n`;
      const read = (
        await call(manager, "get_assignment", {
          project,
          assignment_id: next.id,
        })
      ).result;
      assert.equal(read.todos.length, 1001);
      assert.equal(read.todos[1000].position, 1001);
      assert.equal(
        (
          await call(manager, "close_assignment", {
            project,
            assignment_id: next.id,
            status: "cancelled",
          })
        ).result.assignment.status,
        "cancelled",
      );
    } finally {
      await cos.close();
      await manager.close();
    }
  }),
);
