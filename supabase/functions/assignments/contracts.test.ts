import assert from "node:assert/strict";
import { toolContracts } from "./contracts.ts";

const target = { project: "Atlas 地图", assignment_id: "a3f91c2e" };
Deno.test("creation requires exactly one known worker type", () => {
  const input = { project: "Atlas", goal: "Goal", initial_todos: ["Step"] };
  for (const worker_type of ["coder", "researcher", "influencer"]) {
    assert.equal(
      toolContracts.create_assignment.input.parse({ ...input, worker_type }).worker_type,
      worker_type,
    );
  }
  for (const worker_type of [undefined, "", "general", "Coder", ["coder"], null]) {
    assert.equal(
      toolContracts.create_assignment.input.safeParse({ ...input, worker_type }).success,
      false,
    );
  }
});

Deno.test("creation accepts only known difficulty levels", () => {
  const input = {
    project: "Atlas",
    goal: "Goal",
    initial_todos: ["Step"],
    worker_type: "coder",
  };
  for (const difficulty of ["easy", "medium", "hard", "hail_mary"]) {
    assert.equal(
      toolContracts.create_assignment.input.parse({ ...input, difficulty }).difficulty,
      difficulty,
    );
  }
  for (const difficulty of ["extreme", "", null, 1]) {
    assert.equal(
      toolContracts.create_assignment.input.safeParse({ ...input, difficulty }).success,
      false,
    );
  }
});

Deno.test("creation carries sources and rejects invalid ones", () => {
  const input = {
    project: "Atlas",
    goal: "Goal",
    initial_todos: ["Step"],
    worker_type: "coder",
  };
  const file = "assignment-files/assignments/0a1b2c3d/report.pdf";
  const sources = [
    { kind: "doc_cache", id: "0123456789abcdef", origin: "/home/o/a.pdf" },
    {
      kind: "assignment_file",
      id: file,
      assignment_id: "0a1b2c3d",
      title: "report.pdf",
    },
  ];
  assert.deepEqual(
    toolContracts.create_assignment.input.parse({ ...input, sources }).sources,
    sources,
  );
  assert.equal(toolContracts.create_assignment.input.parse(input).sources, undefined);
  for (const bad of [
    [{ kind: "url" }],
    [{ kind: "assignment_file", id: file, assignment_id: "ffffffff" }],
    [
      {
        kind: "assignment_file",
        id: "https://x.test/signed?token=t",
        assignment_id: "0a1b2c3d",
      },
    ],
    Array.from({ length: 21 }, () => ({ kind: "url", origin: "https://x.test" })),
  ]) {
    assert.equal(
      toolContracts.create_assignment.input.safeParse({
        ...input,
        sources: bad,
      }).success,
      false,
    );
  }
});

const conversation = "6f1e2d3c-4b5a-4987-8a6b-5c4d3e2f1a0b";
Deno.test("claim requires code-owned identity and the worker's type", () => {
  assert.equal(toolContracts.claim_assignment.input.safeParse(target).success, false);
  assert.deepEqual(
    toolContracts.claim_assignment.input.parse({
      ...target,
      claimed_by: "worker-1",
      worker_type: "coder",
      conversation_id: conversation,
    }),
    {
      ...target,
      claimed_by: "worker-1",
      worker_type: "coder",
      conversation_id: conversation,
    },
  );
  for (const conversation_id of [undefined, "", "not-a-uuid"]) {
    assert.equal(
      toolContracts.claim_assignment.input.safeParse({
        ...target,
        claimed_by: "worker-1",
        worker_type: "coder",
        conversation_id,
      }).success,
      false,
    );
  }
  for (const claimed_by of ["", " ", null, "bad\0id"]) {
    assert.equal(
      toolContracts.claim_assignment.input.safeParse({
        ...target,
        claimed_by,
        worker_type: "coder",
        conversation_id: conversation,
      }).success,
      false,
    );
  }
});
Deno.test("strict explicit tool inputs preserve short identity and microsecond tokens", () => {
  for (const name of ["get_assignment", "locate_notes"] as const) {
    assert.equal(toolContracts[name].input.safeParse(target).success, true);
    for (const assignment_id of ["", "A3F91C2E", crypto.randomUUID(), "../a3f91c2e"]) {
      assert.equal(
        toolContracts[name].input.safeParse({ ...target, assignment_id }).success,
        false,
      );
    }
    assert.equal(toolContracts[name].input.safeParse({ ...target, role: "cos" }).success, false);
  }
  const update = {
    ...target,
    position: 2,
    expected_updated_at: "2026-11-04T12:00:00.123456+00:00",
    description: "  Edited\n链接  ",
  };
  assert.deepEqual(toolContracts.update_todo.input.parse(update), update);
  for (const patch of [
    { position: 0 },
    { expected_updated_at: "bad" },
    { description: null },
    { status: "blocked" },
    { description: " " },
  ]) {
    assert.equal(toolContracts.update_todo.input.safeParse({ ...update, ...patch }).success, false);
  }
  const { description: _, ...empty } = update;
  assert.equal(toolContracts.update_todo.input.safeParse(empty).success, false);
  assert.equal(
    toolContracts.append_todos.input.safeParse({ ...target, descriptions: [] }).success,
    false,
  );
  assert.equal(
    toolContracts.append_todos.input.safeParse({
      ...target,
      descriptions: ["A", " "],
    }).success,
    false,
  );
  assert.equal(
    toolContracts.close_assignment.input.safeParse({
      ...target,
      status: "active",
    }).success,
    false,
  );
  assert.equal(
    toolContracts.create_assignment.input.safeParse({
      project: "../bad",
      goal: "Goal",
    }).success,
    false,
  );
  assert.equal(
    toolContracts.list_assignments.input.safeParse({
      project: target.project,
      status: "active",
    }).success,
    true,
  );
  assert.equal(toolContracts.prepare_notes.input.safeParse(target).success, true);
  for (const name of ["prepare_notes", "locate_notes"] as const) {
    for (const field of ["root", "projects_root", "notes_path"]) {
      assert.equal(
        toolContracts[name].input.safeParse({
          ...target,
          [field]: "/chosen/by/model",
        }).success,
        false,
      );
    }
  }
});

Deno.test("creation publishes complete plans and listing may omit project", () => {
  assert.equal(
    toolContracts.create_assignment.input.safeParse({
      project: "Atlas",
      goal: "Build",
    }).success,
    false,
  );
  assert.equal(
    toolContracts.create_assignment.input.safeParse({
      project: "Atlas",
      goal: "Build",
      initial_todos: ["Verify"],
      depends_on_assignment_ids: ["12345678"],
      worker_type: "researcher",
    }).success,
    true,
  );
  assert.equal(
    toolContracts.create_assignment.input.safeParse({
      project: "Atlas",
      goal: "Build",
      initial_todos: [],
    }).success,
    false,
  );
  assert.equal(
    toolContracts.list_assignments.input.safeParse({ status: "in_process" }).success,
    true,
  );
  assert.equal(
    toolContracts.close_assignment.input.safeParse({
      ...target,
      status: "done",
    }).success,
    false,
  );
  assert.equal(
    toolContracts.update_todo.input.safeParse({
      ...target,
      position: 1,
      expected_updated_at: "2026-11-04T12:00:00.123456Z",
      status: "done",
    }).success,
    false,
  );
});

Deno.test("execution requires exact bound tokens and actionable refusal metadata", () => {
  const input = {
    ...target,
    claimed_by: "worker-1",
    claimed_at: "2026-11-04T12:00:00.123456+00:00",
    position: 1,
    expected_updated_at: "2026-11-04T12:00:01.654321+00:00",
    outcome: "completed",
    summary: "Verified",
    evidence: [],
  };
  assert.deepEqual(toolContracts.record_todo_result.input.parse(input), input);
  for (const patch of [
    { claimed_at: undefined },
    { expected_updated_at: "infinity" },
    { summary: "\u00a0" },
    { outcome: "blocked" },
    { evidence: [" "] },
    { blocker: "Unexpected" },
  ]) {
    assert.equal(
      toolContracts.record_todo_result.input.safeParse({ ...input, ...patch }).success,
      false,
    );
  }
  const missing = {
    ok: false,
    code: "missing_dependencies",
    message: "Inspect prerequisites",
  };
  assert.equal(toolContracts.create_assignment.output.safeParse(missing).success, false);
  assert.equal(
    toolContracts.create_assignment.output.safeParse({
      ...missing,
      missing_assignment_ids: ["12345678"],
    }).success,
    true,
  );
  assert.equal(
    toolContracts.start_todo.output.safeParse({
      ok: false,
      code: "stale_update",
      message: "Inspect",
    }).success,
    false,
  );
});

Deno.test("a held TODO result names what it waits for", () => {
  const input = {
    ...target,
    claimed_by: "worker-1",
    claimed_at: "2026-11-04T12:00:00.123456+00:00",
    position: 1,
    expected_updated_at: "2026-11-04T12:00:01.654321+00:00",
    outcome: "held",
    summary: "Draft ready",
    evidence: [],
  };
  assert.equal(
    toolContracts.record_todo_result.input.safeParse({ ...input, blocker: "Manager approval" })
      .success,
    true,
  );
  assert.equal(toolContracts.record_todo_result.input.safeParse(input).success, false);
});

Deno.test("claim earlier notes need a folder that matches the project and assignment", () => {
  const assignment = {
    id: "a3f91c2e",
    project: "Atlas",
    goal: "Goal",
    constraints: "",
    status: "in_process",
    notes_path: null,
    created_at: "2026-11-04T12:00:00+00:00",
    updated_at: "2026-11-04T12:00:00+00:00",
    closed_at: null,
    claimed_at: "2026-11-04T12:00:00+00:00",
    claimed_by: "w",
    worker_type: "coder",
    difficulty: "easy",
    lease_expired_at: null,
    lease_expired: false,
    blocker: null,
    dependencies: [],
    ready: true,
    sources: [],
  };
  const parse = (folder: string, assignment_id = "b1b1b1b1") =>
    toolContracts.claim_assignment.output.safeParse({
      ok: true,
      assignment,
      todos: [],
      earlierNotes: [{ assignment_id, goal: "G", folder }],
    }).success;
  assert.equal(parse("Atlas 地图/work/b1b1b1b1"), true);
  assert.equal(parse("Atlas/work/../x"), false);
  assert.equal(parse("Atlas/work/c2c2c2c2"), false);
  assert.equal(parse("a/b/work/b1b1b1b1"), false);
  assert.equal(parse("/work/b1b1b1b1"), false);
});
