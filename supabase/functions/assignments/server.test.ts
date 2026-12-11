import assert from "node:assert/strict";
import { createAssignmentHandler, type Rpc } from "./server.ts";

const assignment = {
  id: "a3f91c2e",
  project: "Atlas",
  goal: "Goal",
  constraints: "",
  status: "active",
  notes_path: null,
  created_at: "2026-11-04T12:00:00+00:00",
  updated_at: "2026-11-04T12:00:00+00:00",
  closed_at: null,
  claimed_at: null,
  claimed_by: null,
  worker_type: "coder",
  difficulty: "easy",
  lease_expired_at: null,
  lease_expired: false,
  blocker: null,
  dependencies: [],
  ready: true,
  sources: [],
};

async function call(
  rpc: Rpc,
  name: string,
  args: Record<string, unknown>,
  rootHeader: string | null = encodeURIComponent("/local/.battuta/projects"),
  handler = createAssignmentHandler(rpc),
) {
  const response = await handler(
    new Request("http://localhost/mcp", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json, text/event-stream",
        ...(rootHeader === null ? {} : { "X-Battuta-Projects-Root": rootHeader }),
      },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "tools/call",
        params: { name, arguments: args },
      }),
    }),
  );
  const text = await response.text();
  const payload = response.headers.get("Content-Type")?.includes("text/event-stream")
    ? text
        .split("\n")
        .find((line) => line.startsWith("data: "))!
        .slice(6)
    : text;
  return JSON.parse(payload).result;
}

Deno.test("unknown worker types refuse before RPC and name the valid types", async () => {
  for (const [name, input] of [
    [
      "create_assignment",
      { project: "Atlas", goal: "Goal", initial_todos: ["Step"], worker_type: "general" },
    ],
    [
      "claim_assignment",
      {
        project: "Atlas",
        assignment_id: "a3f91c2e",
        claimed_by: "worker-1",
        worker_type: "general",
        conversation_id: "6f1e2d3c-4b5a-4987-8a6b-5c4d3e2f1a0b",
      },
    ],
  ] as const) {
    let calls = 0;
    const result = await call(
      () => {
        calls++;
        return Promise.resolve({ data: null, error: null });
      },
      name,
      input,
    );
    assert.equal(calls, 0);
    assert.equal(result.isError, true);
    assert.match(result.content[0].text, /worker_type.*"coder"\|"researcher"\|"influencer"/);
  }
});

Deno.test("a claim for another worker type is a typed refusal", async () => {
  const refusal = {
    ok: false,
    code: "worker_type_mismatch",
    message: "This assignment is for a different worker type. Nothing was claimed.",
    assignment: { ...assignment, worker_type: "researcher" },
  };
  const result = await call(
    (rpcName, args) => {
      assert.equal(rpcName, "assignment_claim");
      assert.equal(args.p_worker_type, "coder");
      return Promise.resolve({ data: refusal, error: null });
    },
    "claim_assignment",
    {
      project: "Atlas",
      assignment_id: "a3f91c2e",
      claimed_by: "worker-1",
      worker_type: "coder",
      conversation_id: "6f1e2d3c-4b5a-4987-8a6b-5c4d3e2f1a0b",
    },
  );
  assert.equal(result.isError, true);
  assert.equal(result.structuredContent.code, "worker_type_mismatch");
});

Deno.test(
  "MCP preserves exact update target/token and exposes structured business refusals",
  async () => {
    const token = "2026-11-04T12:00:00.123456+00:00";
    const result = await call(
      (name, args) => {
        assert.equal(name, "assignment_update_todo");
        assert.deepEqual(args, {
          p_project: "Atlas",
          p_assignment_id: "a3f91c2e",
          p_position: 2,
          p_expected_updated_at: token,
          p_status: "cancelled",
        });
        return Promise.resolve({
          data: {
            ok: false,
            code: "assignment_closed",
            message: "Closed",
            assignment: {
              ...assignment,
              status: "cancelled",
              closed_at: assignment.updated_at,
              ready: false,
            },
          },
          error: null,
        });
      },
      "update_todo",
      {
        project: "Atlas",
        assignment_id: "a3f91c2e",
        position: 2,
        expected_updated_at: token,
        status: "cancelled",
      },
    );
    assert.equal(result.isError, true);
    assert.equal(result.structuredContent.code, "assignment_closed");
  },
);

Deno.test("MCP sanitizes backend errors, throws, and malformed output", async () => {
  for (const rpc of [
    () => Promise.resolve({ data: null, error: { message: "private-sentinel", code: "500" } }),
    () => Promise.reject(new Error("private-sentinel")),
    () => Promise.resolve({ data: { ok: true, assignments: "private-sentinel" }, error: null }),
  ]) {
    for (const tool of ["list_assignments", "prepare_notes"]) {
      const result = await call(rpc, tool, {
        project: assignment.project,
        ...(tool === "prepare_notes" ? { assignment_id: assignment.id } : {}),
      });
      assert.equal(result.isError, true);
      if (tool === "prepare_notes") {
        assert.deepEqual(Object.keys(result.structuredContent).sort(), [
          "nextStep",
          "ok",
          "reason",
        ]);
        assert.equal(result.structuredContent.ok, false);
        assert.ok(result.structuredContent.reason);
        assert.ok(result.structuredContent.nextStep);
        assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
      } else assert.equal(result.structuredContent.code, "backend_error");
      assert.equal(JSON.stringify(result).includes("private-sentinel"), false);
    }
  }
});

Deno.test("note tools return caller-local guidance respecting assignment status", async () => {
  for (const status of ["active", "in_process", "blocked", "done", "cancelled"]) {
    for (const tool of status === "active" ? ["prepare_notes", "locate_notes"] : ["locate_notes"]) {
      const notes_path = "/old-host/.battuta/projects/Atlas/work/a3f91c2e/note.md";
      const notes_ref = "Atlas/work/a3f91c2e/note.md";
      const result = await call(
        () =>
          Promise.resolve({
            data: {
              ok: true,
              notes_ref,
              editable: !["done", "cancelled"].includes(status),
              assignment: {
                ...assignment,
                id: "a3f91c2e",
                project: "Atlas",
                goal: "Goal",
                constraints: "",
                status,
                claimed_at: ["in_process", "blocked"].includes(status)
                  ? assignment.created_at
                  : null,
                lease_expired_at: ["in_process", "blocked"].includes(status)
                  ? "2026-11-04T12:45:00+00:00"
                  : null,
                lease_expired: false,
                blocker: status === "blocked" ? "Missing input" : null,
                ready: status === "active",
                notes_path,
                created_at: "2026-11-04T12:00:00+00:00",
                updated_at: "2026-11-04T12:00:00+00:00",
                closed_at: ["done", "cancelled"].includes(status)
                  ? "2026-11-04T12:00:00+00:00"
                  : null,
              },
            },
            error: null,
          }),
        tool,
        {
          project: "Atlas",
          assignment_id: "a3f91c2e",
        },
      );
      assert.deepEqual(Object.keys(result.structuredContent).sort(), ["nextStep", "ok"]);
      assert.equal(result.structuredContent.ok, true);
      assert.ok(
        result.structuredContent.nextStep.includes(`/local/.battuta/projects/${notes_ref}`),
      );
      assert.match(
        result.structuredContent.nextStep,
        ["done", "cancelled"].includes(status) ? /read.only/i : /edit/i,
      );
      assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
    }
  }
});

Deno.test(
  "note reference validation rejects remote paths, traversal and unrelated assignments",
  async () => {
    for (const notes_ref of [
      "/other-host/note.md",
      "../work/a3f91c2e/note.md",
      "Other/work/a3f91c2e/note.md",
      "projects/Atlas/work/a3f91c2e/note.md",
    ]) {
      const response = await call(
        () =>
          Promise.resolve({
            data: { ok: true, assignment, notes_ref, editable: true },
            error: null,
          }),
        "locate_notes",
        { project: assignment.project, assignment_id: assignment.id },
      );
      assert.equal(response.isError, true);
      assert.equal(response.structuredContent?.notes_ref, undefined);
    }
  },
);

Deno.test("note roots are caller metadata and invalid roots refuse before RPC", async () => {
  for (const root of [
    null,
    "",
    "relative",
    "~/.battuta/projects",
    "/local/../escape",
    "/local/./projects",
    "/local\\projects",
    "/local/\u0000projects",
    "/local/\nprojects",
    "${PROJECTS_ROOT}",
  ]) {
    for (const name of ["prepare_notes", "locate_notes"]) {
      let calls = 0;
      const result = await call(
        () => {
          calls++;
          return Promise.resolve({ data: null, error: null });
        },
        name,
        { project: assignment.project, assignment_id: assignment.id },
        root === null ? null : encodeURIComponent(root),
      );
      assert.equal(calls, 0);
      assert.equal(result.isError, true);
      assert.equal(result.structuredContent.ok, false);
      assert.ok(result.structuredContent.reason);
      assert.ok(result.structuredContent.nextStep);
      assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
    }
  }
  const malformed = await call(
    () => {
      throw new Error("must not reach RPC");
    },
    "prepare_notes",
    { project: assignment.project, assignment_id: assignment.id },
    "%ZZ",
  );
  assert.equal(malformed.structuredContent.ok, false);
  const listed = await call(
    () => Promise.resolve({ data: { ok: true, assignments: [] }, error: null }),
    "list_assignments",
    {},
    null,
  );
  assert.equal(listed.isError, false);
});

Deno.test("note paths are resolved per request, decoding caller roots exactly once", async () => {
  const rpc: Rpc = (_name, args) => {
    assert.deepEqual(args, { p_project: assignment.project, p_assignment_id: assignment.id });
    return Promise.resolve({
      data: { ok: true, assignment, notes_ref: "Atlas/work/a3f91c2e/note.md", editable: true },
      error: null,
    });
  };
  const handler = createAssignmentHandler(rpc);
  const roots = ["/home/worker-a/.battuta/projects/", "/Users/测试 space%2F#/.battuta/projects"];
  const results = await Promise.all(
    roots.map((root) =>
      call(
        rpc,
        "prepare_notes",
        { project: assignment.project, assignment_id: assignment.id },
        encodeURIComponent(root),
        handler,
      ),
    ),
  );
  for (const [index, result] of results.entries()) {
    assert.equal(result.isError, false);
    assert.ok(
      result.structuredContent.nextStep.includes(
        `${roots[index].replace(/\/$/, "")}/Atlas/work/a3f91c2e/note.md`,
      ),
    );
    assert.equal(result.structuredContent.notes_ref, undefined);
  }
});

Deno.test("closed unprepared notes have no invented local path", async () => {
  const result = await call(
    () =>
      Promise.resolve({
        data: {
          ok: true,
          assignment: { ...assignment, status: "done" },
          notes_ref: null,
          editable: false,
        },
        error: null,
      }),
    "locate_notes",
    { project: assignment.project, assignment_id: assignment.id },
  );
  assert.equal(result.isError, false);
  assert.match(result.structuredContent.nextStep, /no .*note/i);
  assert.match(result.structuredContent.nextStep, /read.only/i);
});

Deno.test("unprepared note failures provide recovery without exposing backend fields", async () => {
  const result = await call(
    () =>
      Promise.resolve({
        data: { ok: false, code: "notes_unprepared", message: "Not prepared", assignment },
        error: null,
      }),
    "locate_notes",
    { project: assignment.project, assignment_id: assignment.id },
  );
  assert.equal(result.isError, true);
  assert.equal(result.structuredContent.ok, false);
  assert.ok(result.structuredContent.reason);
  assert.match(result.structuredContent.nextStep, /prepare_notes/);
  assert.deepEqual(Object.keys(result.structuredContent).sort(), ["nextStep", "ok", "reason"]);
  assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
});

Deno.test(
  "claim-bound writes preserve exact claim tokens and incomplete recovery data is rejected",
  async () => {
    const claimed_at = "2026-11-04T12:00:00.123456+00:00";
    const result = await call(
      (name, args) => {
        assert.equal(name, "assignment_block");
        assert.equal(args.p_claimed_at, claimed_at);
        return Promise.resolve({
          data: { ok: false, code: "stale_claim", message: "Inspect", assignment },
          error: null,
        });
      },
      "block_assignment",
      { project: "Atlas", assignment_id: "a3f91c2e", claimed_at, blocker: "Provider unavailable" },
    );
    assert.equal(result.structuredContent.code, "stale_claim");
    const malformed = await call(
      () =>
        Promise.resolve({
          data: { ok: false, code: "missing_dependencies", message: "Inspect" },
          error: null,
        }),
      "create_assignment",
      { project: "Atlas", goal: "Goal", initial_todos: ["Step"], worker_type: "coder" },
    );
    assert.equal(malformed.structuredContent.code, "backend_error");
  },
);

const settings = {
  lease: { duration: 600 },
  heartbeat: { interval: 60 },
  expiry: { check_interval: 60 },
  progress: { report_after: 600 },
  ask: { chase_after: 1800 },
  delegate: {
    inactivity_timeout: 300,
    max_runs: 3,
    effort: { easy: "low", medium: "medium", hard: "high", hail_mary: "xhigh" },
    models: {
      coder: {
        plan: { harness: "claude", model: "claude-opus-5-5" },
        implement: { harness: "claude", model: "claude-sonnet-5-5" },
        review: { harness: "agy", model: "gemini-4-neon" },
      },
      researcher: {
        plan: { harness: "claude", model: "claude-sonnet-5-5" },
        research: { harness: "agy", model: "gemini-4-neon" },
        review: { harness: "agy", model: "gemini-4-hydrogen" },
      },
    },
  },
  roles: { manager: "manager" },
  messages: Object.fromEntries(
    [
      "expiry_blocker",
      "manager_expiry_notice",
      "dependents_blocked_notice",
      "progress_request",
      "idle_reminder",
      "no_report_blocker",
      "ask_chase",
    ].map((name) => [name, { objective: `${name} objective`, body: `${name} body` }]),
  ),
};

Deno.test("renew_assignment forwards the claim to assignment_renew", async () => {
  const seen: [string, Record<string, unknown>][] = [];
  const claim = {
    project: "Atlas",
    assignment_id: "a3f91c2e",
    claimed_at: "2026-11-25T12:00:00.000001Z",
    claimed_by: "worker-1",
  };
  const result = await call(
    (name, args) => {
      seen.push([name, args]);
      return Promise.resolve({ data: { ok: true, assignment }, error: null });
    },
    "renew_assignment",
    claim,
  );
  assert.equal(result.isError, false);
  assert.deepEqual(seen, [
    [
      "assignment_renew",
      {
        p_project: "Atlas",
        p_assignment_id: "a3f91c2e",
        p_claimed_at: claim.claimed_at,
        p_claimed_by: "worker-1",
      },
    ],
  ]);
});

Deno.test("get_lifecycle_settings returns settings or the not_configured refusal", async () => {
  const ok = await call(
    (name) => {
      assert.equal(name, "assignment_settings_get");
      return Promise.resolve({ data: { ok: true, settings }, error: null });
    },
    "get_lifecycle_settings",
    {},
  );
  assert.equal(ok.isError, false);
  assert.deepEqual(ok.structuredContent.settings, settings);
  const refused = await call(
    () =>
      Promise.resolve({
        data: { ok: false, code: "not_configured", message: "Lifecycle settings are not synced." },
        error: null,
      }),
    "get_lifecycle_settings",
    {},
  );
  assert.equal(refused.isError, true);
  assert.equal(refused.structuredContent.code, "not_configured");
});

Deno.test(
  "get_lifecycle_settings refuses stored settings without the delegate effort table",
  async () => {
    const delegate: Record<string, unknown> = { ...settings.delegate };
    delete delegate.effort;
    const result = await call(
      () =>
        Promise.resolve({ data: { ok: true, settings: { ...settings, delegate } }, error: null }),
      "get_lifecycle_settings",
      {},
    );
    assert.equal(result.isError, true);
  },
);

const claimInput = {
  project: "Atlas",
  assignment_id: "a3f91c2e",
  claimed_by: "worker-1",
  worker_type: "coder",
  conversation_id: "6f1e2d3c-4b5a-4987-8a6b-5c4d3e2f1a0b",
};
const claimed = { ok: true, assignment: { ...assignment, status: "in_process" }, todos: [] };

Deno.test("a confirmed claim carries earlier notes", async () => {
  const earlier_notes = [{ assignment_id: "b1b1b1b1", goal: "G", folder: "Atlas/work/b1b1b1b1" }];
  const result = await call(
    (name, args) => {
      if (name === "assignment_earlier_notes") {
        assert.deepEqual(args, { p_project: "Atlas", p_assignment_id: "a3f91c2e" });
        return Promise.resolve({ data: { ok: true, earlier_notes }, error: null });
      }
      return Promise.resolve({ data: claimed, error: null });
    },
    "claim_assignment",
    claimInput,
  );
  assert.notEqual(result.isError, true);
  assert.deepEqual(result.structuredContent.earlierNotes, earlier_notes);
});

Deno.test("an earlier notes lookup failure never fails the claim", async () => {
  const lookups: Array<() => ReturnType<Rpc>> = [
    () => Promise.resolve({ data: null, error: { message: "x" } }),
    () => Promise.reject(new Error("down")),
    () => Promise.resolve({ data: { ok: false, code: "not_found", message: "x" }, error: null }),
    () => Promise.resolve({ data: { ok: true, earlier_notes: [] }, error: null }),
    () =>
      Promise.resolve({
        data: {
          ok: true,
          earlier_notes: [{ assignment_id: "b1b1b1b1", goal: "G", folder: "Atlas/work/../x" }],
        },
        error: null,
      }),
  ];
  for (const lookup of lookups) {
    const result = await call(
      (name) =>
        name === "assignment_earlier_notes"
          ? lookup()
          : Promise.resolve({ data: claimed, error: null }),
      "claim_assignment",
      claimInput,
    );
    assert.notEqual(result.isError, true);
    assert.equal(result.structuredContent.ok, true);
    assert.equal(result.structuredContent.earlierNotes, undefined);
  }
});
