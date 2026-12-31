import { z } from "zod";
import { sourceMatchesAssignment, SOURCES_SCHEMA, type SourceValue } from "../_shared/sources.ts";

const text = z
  .string()
  .refine(
    (value) => /\S/u.test(value) && !value.includes("\0"),
    "Expected nonblank text without NUL",
  );
const project = text.refine(
  (value) => !value.startsWith(".") && !/[/\\\p{Cc}]/u.test(value),
  "Expected a registered project name",
);
const id = z.string().regex(/^[0-9a-f]{8}$/);
const timestamp = z.iso.datetime({ offset: true });
const assignmentStatus = z.enum(["active", "in_process", "blocked", "done", "cancelled"]);
const difficulty = z.enum(["easy", "medium", "hard", "hail_mary"]);
export const workerType = z
  .enum(["coder", "researcher", "influencer", "ml", "marketer"])
  .describe(
    "The only worker type that may claim this assignment: coder (build, test, review code), researcher (investigate and report cited findings), influencer (operate the team phone), ml (write machine-learning code and run it on Colab accelerators) or marketer (draft search campaigns and reports with the marketing tools).",
  );
const sources = (z.fromJSONSchema(SOURCES_SCHEMA as never) as z.ZodType<SourceValue[]>).refine(
  (list) => list.every(sourceMatchesAssignment),
  "An assignment_file source's path must name its assignment_id",
);
const todoStatus = z.enum(["todo", "in_progress", "blocked", "done", "cancelled"]);
const assignment = z.object({
  id,
  project,
  goal: text,
  constraints: z.string(),
  status: assignmentStatus,
  notes_path: z.string().nullable(),
  created_at: timestamp,
  updated_at: timestamp,
  closed_at: timestamp.nullable(),
  claimed_at: timestamp.nullable(),
  claimed_by: text.nullable(),
  worker_type: text,
  difficulty,
  lease_expired_at: timestamp.nullable(),
  lease_expired: z.boolean(),
  blocker: text.nullable(),
  dependencies: z.array(z.object({ assignment_id: id, project, status: assignmentStatus })),
  ready: z.boolean(),
  sources,
});
const todo = z.object({
  assignment_id: id,
  position: z.number().int().positive(),
  description: text,
  status: todoStatus,
  outcome: z.string(),
  evidence: z.array(text),
  blocker: text.nullable(),
  held_for: text.nullable().optional(),
  created_at: timestamp,
  updated_at: timestamp,
});
const refused = z.object({ ok: z.literal(false), message: text });
const failure = z.discriminatedUnion("code", [
  refused.extend({ code: z.literal("worker_type_mismatch"), assignment }),
  refused.extend({
    code: z.literal("missing_dependencies"),
    missing_assignment_ids: z.array(id).min(1),
  }),
  refused.extend({
    code: z.literal("not_claimable"),
    assignment,
    reason: z.enum(["status", "claimed", "dependencies", "no_executable_todos", "todo_state"]),
  }),
  refused.extend({ code: z.literal("stale_claim"), assignment }),
  refused.extend({ code: z.literal("stale_update"), todo }),
  refused.extend({
    code: z.literal("unfinished_todos"),
    unfinished: z.array(todo),
  }),
  refused.extend({ code: z.literal("assignment_closed"), assignment }),
  refused
    .extend({
      code: z.literal("invalid_transition"),
      assignment: assignment.optional(),
      todo: todo.optional(),
    })
    .refine(
      (value) => value.assignment !== undefined || value.todo !== undefined,
      "Expected current assignment or TODO",
    ),
  refused.extend({ code: z.literal("notes_unprepared"), assignment }),
  refused.extend({ code: z.literal("notes_path_conflict"), assignment }),
  refused.extend({ code: z.literal("id_exhausted") }),
  refused.extend({ code: z.literal("not_found") }),
  refused.extend({ code: z.literal("invalid_input") }),
  refused.extend({ code: z.literal("backend_error") }),
  refused.extend({ code: z.literal("not_configured") }),
]);
const assigned = z.object({ ok: z.literal(true), assignment });
const detail = assigned.extend({ todos: z.array(todo) });
const earlierNote = z
  .strictObject({ assignment_id: id, goal: text, folder: text })
  .refine((note) => {
    const suffix = `/work/${note.assignment_id}`;
    return (
      note.folder.endsWith(suffix) &&
      project.safeParse(note.folder.slice(0, -suffix.length)).success
    );
  }, "Expected folder <project>/work/<assignment_id>");
const claimed = detail.extend({ earlierNotes: z.array(earlierNote).optional() });
const progressed = assigned.extend({ todo });
export const absolutePath = z
  .string()
  .min(1)
  .refine(
    (value) =>
      value.startsWith("/") &&
      !/[\\\p{Cc}]/u.test(value) &&
      !value.split("/").some((part) => part === "." || part === ".."),
    "Expected an absolute local path without traversal or control characters",
  );
const noteReference = z
  .object({
    ok: z.literal(true),
    assignment,
    notes_ref: z
      .string()
      .refine((value) => {
        const match = /^(.+)\/work\/[0-9a-f]{8}\/note[.]md$/.exec(value);
        return match !== null && project.safeParse(match[1]).success;
      }, "Expected a host-neutral assignment note reference")
      .nullable(),
    editable: z.boolean(),
    guidance: z.string().optional(),
  })
  .refine(
    (value) =>
      value.notes_ref === null ||
      value.notes_ref === `${value.assignment.project}/work/${value.assignment.id}/note.md`,
    "Note reference must identify this assignment",
  );
export const noteReferenceResult = z.union([noteReference, failure]);
const notes = z.union([
  z.strictObject({ ok: z.literal(true), nextStep: text.optional() }),
  z.strictObject({
    ok: z.literal(false),
    reason: text,
    nextStep: text.optional(),
  }),
]);
const target = { project, assignment_id: id };
const claim = {
  ...target,
  claimed_at: timestamp,
  claimed_by: text.nullable().default(null),
};
const item = {
  ...claim,
  position: z.number().int().positive().max(2147483647),
  expected_updated_at: timestamp,
};
const report = { ...item, summary: text, evidence: z.array(text) };
const seconds = z.number().int().positive();
const effort = z.enum(["low", "medium", "high", "xhigh"]);
const modelRow = z.strictObject({
  harness: z.enum(["claude", "agy"]),
  model: z.string().regex(/^\S+$/u),
});
const modelPhases = z
  .record(z.string().min(1), modelRow)
  .refine((rows) => Object.keys(rows).length > 0, "at least one phase is required");
const message = z.object({ objective: text, body: text });
// Stored lifecycle settings: durations in integer seconds, synced from config/assignment-lifecycle.yaml.
const lifecycleSettings = z.object({
  lease: z.object({ duration: seconds }),
  heartbeat: z.object({ interval: seconds }),
  expiry: z.object({ check_interval: seconds }),
  progress: z.object({ report_after: seconds }),
  ask: z.object({ chase_after: seconds }),
  delegate: z.strictObject({
    inactivity_timeout: seconds,
    max_runs: z.number().int().positive(),
    effort: z.strictObject({
      easy: effort,
      medium: effort,
      hard: effort,
      hail_mary: effort,
    }),
    models: z.strictObject({
      coder: modelPhases.optional(),
      researcher: modelPhases.optional(),
      ml: modelPhases.optional(),
    }),
  }),
  roles: z.object({ manager: text }),
  messages: z.object({
    expiry_blocker: message,
    manager_expiry_notice: message,
    dependents_blocked_notice: message,
    progress_request: message,
    idle_reminder: message,
    no_report_blocker: message,
    ask_chase: message,
  }),
});

export const toolContracts = {
  create_assignment: {
    input: z.strictObject({
      project,
      goal: text,
      constraints: z.string().optional(),
      initial_todos: z.array(text).min(1),
      depends_on_assignment_ids: z.array(id).optional(),
      difficulty: difficulty.optional(),
      worker_type: workerType,
      sources: sources.optional(),
    }),
    output: z.union([detail, failure]),
  },
  list_assignments: {
    input: z.strictObject({
      project: project.optional(),
      status: assignmentStatus.optional(),
    }),
    output: z.union([z.object({ ok: z.literal(true), assignments: z.array(assignment) }), failure]),
  },
  get_assignment: {
    input: z.strictObject(target),
    output: z.union([detail, failure]),
  },
  append_todos: {
    input: z.strictObject({ ...target, descriptions: z.array(text).min(1) }),
    output: z.union([z.object({ ok: z.literal(true), todos: z.array(todo) }), failure]),
  },
  update_todo: {
    input: z
      .strictObject({
        ...target,
        position: z.number().int().positive().max(2147483647),
        expected_updated_at: timestamp,
        description: text.optional(),
        status: z.literal("cancelled").optional(),
      })
      .refine(
        (value) => value.description !== undefined || value.status !== undefined,
        "Supply at least one item field",
      ),
    output: z.union([z.object({ ok: z.literal(true), todo }), failure]),
  },
  close_assignment: {
    input: z.strictObject({ ...target, status: z.literal("cancelled") }),
    output: z.union([assigned, failure]),
  },
  prepare_notes: {
    input: z.strictObject(target),
    output: notes,
  },
  locate_notes: { input: z.strictObject(target), output: notes },
  claim_assignment: {
    input: z.strictObject({
      ...target,
      claimed_by: text,
      worker_type: workerType,
      conversation_id: z.uuid(),
    }),
    output: z.union([claimed, failure]),
  },
  start_todo: {
    input: z.strictObject(item),
    output: z.union([progressed, failure]),
  },
  record_todo_result: {
    input: z.discriminatedUnion("outcome", [
      z.strictObject({ ...report, outcome: z.literal("completed") }),
      z.strictObject({
        ...report,
        outcome: z.literal("blocked"),
        blocker: text,
      }),
      z.strictObject({ ...report, outcome: z.literal("held"), blocker: text }),
    ]),
    output: z.union([progressed, failure]),
  },
  block_assignment: {
    input: z.strictObject({ ...claim, blocker: text }),
    output: z.union([assigned, failure]),
  },
  finish_assignment: {
    input: z.strictObject(claim),
    output: z.union([assigned, failure]),
  },
  renew_assignment: {
    input: z.strictObject(claim),
    output: z.union([assigned, failure]),
  },
  get_lifecycle_settings: {
    input: z.strictObject({}),
    output: z.union([z.object({ ok: z.literal(true), settings: lifecycleSettings }), failure]),
  },
  reactivate_assignment: {
    input: z.strictObject(target),
    output: z.union([detail, failure]),
  },
};
export type ToolName = keyof typeof toolContracts;
