import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type, type Static, type TSchema } from "typebox";
import { Format } from "typebox/format";
import { Value } from "typebox/value";
import { SOURCES_SCHEMA, type SourceValue } from "../supabase/functions/_shared/sources.ts";

Format.Set("date-time", Format.IsDateTime);
const text = Type.String({ minLength: 1, pattern: "\\S" });
const id = Type.String({ pattern: "^[0-9a-f]{8}$" });
const time = Type.String({ format: "date-time" });
const difficulty = Type.Union([
  Type.Literal("easy"),
  Type.Literal("medium"),
  Type.Literal("hard"),
  Type.Literal("hail_mary"),
]);
export type Difficulty = Static<typeof difficulty>;
const SavedBindingSchema = Type.Object(
  {
    project: text,
    assignment_id: id,
    claimed_at: time,
    claimed_by: Type.Optional(Type.Union([text, Type.Null()])),
    difficulty,
    session_file: Type.Optional(Type.String()),
    earlier_notes: Type.Optional(Type.String()),
  },
  { additionalProperties: false },
);
export function parseBinding(value: unknown, sessionFile: string) {
  const saved = parseValue(SavedBindingSchema, value);
  return { ...saved, claimed_by: saved.claimed_by ?? null, session_file: sessionFile };
}
/** The latest assignment binding recorded in the session, or undefined when it is not bound. */
export function currentBinding(ctx: Pick<ExtensionContext, "sessionManager">) {
  const entry = [...ctx.sessionManager.getEntries()]
    .reverse()
    .find((entry) => entry.type === "custom" && entry.customType === "assignment-binding");
  return entry?.type === "custom"
    ? parseBinding(entry.data, ctx.sessionManager.getSessionFile() ?? "")
    : undefined;
}
const assignmentStatus = Type.Union([
  Type.Literal("active"),
  Type.Literal("in_process"),
  Type.Literal("blocked"),
  Type.Literal("done"),
  Type.Literal("cancelled"),
]);
const todoStatus = Type.Union([
  Type.Literal("todo"),
  Type.Literal("in_progress"),
  Type.Literal("blocked"),
  Type.Literal("done"),
  Type.Literal("cancelled"),
]);
export const AssignmentSchema = Type.Object(
  {
    id,
    project: text,
    goal: text,
    constraints: Type.String(),
    status: assignmentStatus,
    notes_path: Type.Union([Type.String(), Type.Null()]),
    created_at: time,
    updated_at: time,
    closed_at: Type.Union([time, Type.Null()]),
    claimed_at: Type.Union([time, Type.Null()]),
    claimed_by: Type.Union([text, Type.Null()]),
    worker_type: text,
    difficulty,
    lease_expired_at: Type.Union([time, Type.Null()]),
    lease_expired: Type.Boolean(),
    blocker: Type.Union([text, Type.Null()]),
    dependencies: Type.Array(
      Type.Object(
        { assignment_id: id, project: text, status: assignmentStatus },
        { additionalProperties: false },
      ),
    ),
    ready: Type.Boolean(),
    sources: Type.Unsafe<SourceValue[]>(SOURCES_SCHEMA),
  },
  { additionalProperties: false },
);
export const TodoSchema = Type.Object(
  {
    assignment_id: id,
    position: Type.Integer({ minimum: 1, maximum: 2147483647 }),
    description: text,
    status: todoStatus,
    outcome: Type.String(),
    evidence: Type.Array(text),
    blocker: Type.Union([text, Type.Null()]),
    // What a held TODO waits for; null or absent when it is not held.
    held_for: Type.Optional(Type.Union([text, Type.Null()])),
    created_at: time,
    updated_at: time,
  },
  { additionalProperties: false },
);
export const AssignedSchema = Type.Object(
  { ok: Type.Literal(true), assignment: AssignmentSchema },
  { additionalProperties: false },
);
export const DetailSchema = Type.Object(
  { ...AssignedSchema.properties, todos: Type.Array(TodoSchema) },
  { additionalProperties: false },
);
// Mirrors the project and id rules of ensureAssignmentWorkspace.
const EarlierNoteSchema = Type.Refine(
  Type.Object(
    { assignment_id: id, goal: Type.String(), folder: Type.String() },
    { additionalProperties: false },
  ),
  ({ assignment_id, folder }) => {
    const [project, work, folderId, ...rest] = folder.split("/");
    return (
      rest.length === 0 &&
      work === "work" &&
      folderId === assignment_id &&
      /\S/u.test(project) &&
      !project.startsWith(".") &&
      !/[\\\p{Cc}]/u.test(project)
    );
  },
);
export type EarlierNote = Static<typeof EarlierNoteSchema>;
/** Keeps the valid entries; a bad one must never fail a claim. */
export const validEarlierNotes = (notes: unknown[] | undefined): EarlierNote[] =>
  (notes ?? []).filter((entry): entry is EarlierNote => Value.Check(EarlierNoteSchema, entry));
export const ClaimedSchema = Type.Object(
  { ...DetailSchema.properties, earlierNotes: Type.Optional(Type.Array(Type.Unknown())) },
  { additionalProperties: false },
);
export const ProgressSchema = Type.Object(
  { ...AssignedSchema.properties, todo: TodoSchema },
  { additionalProperties: false },
);
export const ListSchema = Type.Object(
  { ok: Type.Literal(true), assignments: Type.Array(AssignmentSchema) },
  { additionalProperties: false },
);
const refused = { ok: Type.Literal(false), message: text };
export const FailureSchema = Type.Union([
  Type.Object({
    ...refused,
    code: Type.Literal("worker_type_mismatch"),
    assignment: AssignmentSchema,
  }),
  Type.Object({
    ...refused,
    code: Type.Literal("missing_dependencies"),
    missing_assignment_ids: Type.Array(id, { minItems: 1 }),
  }),
  Type.Object({
    ...refused,
    code: Type.Literal("not_claimable"),
    assignment: AssignmentSchema,
    reason: Type.Union([
      Type.Literal("status"),
      Type.Literal("claimed"),
      Type.Literal("dependencies"),
      Type.Literal("no_executable_todos"),
      Type.Literal("todo_state"),
    ]),
  }),
  Type.Object({ ...refused, code: Type.Literal("stale_claim"), assignment: AssignmentSchema }),
  Type.Object({ ...refused, code: Type.Literal("stale_update"), todo: TodoSchema }),
  Type.Object({
    ...refused,
    code: Type.Literal("unfinished_todos"),
    unfinished: Type.Array(TodoSchema),
  }),
  Type.Object({
    ...refused,
    code: Type.Literal("assignment_closed"),
    assignment: AssignmentSchema,
  }),
  Type.Object({
    ...refused,
    code: Type.Literal("invalid_transition"),
    assignment: Type.Optional(AssignmentSchema),
    todo: Type.Optional(TodoSchema),
  }),
  Type.Object({ ...refused, code: Type.Literal("notes_unprepared"), assignment: AssignmentSchema }),
  Type.Object({
    ...refused,
    code: Type.Literal("notes_path_conflict"),
    assignment: AssignmentSchema,
  }),
  Type.Object({ ...refused, code: Type.Literal("id_exhausted") }),
  Type.Object({ ...refused, code: Type.Literal("not_found") }),
  Type.Object({ ...refused, code: Type.Literal("invalid_input") }),
  Type.Object({ ...refused, code: Type.Literal("backend_error") }),
  Type.Object({ ...refused, code: Type.Literal("not_configured") }),
]);
const seconds = Type.Integer({ minimum: 1 });
const strict = <P extends Parameters<typeof Type.Object>[0]>(properties: P) =>
  Type.Object(properties, { additionalProperties: false });
export const EFFORTS = ["low", "medium", "high", "xhigh"] as const;
export type Effort = (typeof EFFORTS)[number];
export const DELEGATE_HARNESSES = ["claude", "agy"] as const;
export type HarnessName = (typeof DELEGATE_HARNESSES)[number];
const literals = <T extends readonly string[]>(values: T) =>
  Type.Union(values.map((value) => Type.Literal(value))) as TSchema;
const ModelRowSchema = strict({
  harness: literals(DELEGATE_HARNESSES),
  model: Type.String({ pattern: "^\\S+$" }),
});
const ModelPhasesSchema = Type.Record(text, ModelRowSchema, { minProperties: 1 });
const LifecycleMessageSchema = strict({ objective: text, body: text });
/** Stored lifecycle settings (durations in seconds), synced from config/assignment-lifecycle.yaml. */
export const LifecycleSettingsSchema = strict({
  lease: strict({ duration: seconds }),
  heartbeat: strict({ interval: seconds }),
  expiry: strict({ check_interval: seconds }),
  progress: strict({ report_after: seconds }),
  ask: strict({ chase_after: seconds }),
  delegate: strict({
    inactivity_timeout: seconds,
    max_runs: Type.Integer({ minimum: 1 }),
    effort: strict({
      easy: literals(EFFORTS),
      medium: literals(EFFORTS),
      hard: literals(EFFORTS),
      hail_mary: literals(EFFORTS),
    }),
    models: strict({
      coder: Type.Optional(ModelPhasesSchema),
      researcher: Type.Optional(ModelPhasesSchema),
      ml: Type.Optional(ModelPhasesSchema),
    }),
  }),
  roles: strict({ manager: text }),
  messages: strict({
    expiry_blocker: LifecycleMessageSchema,
    manager_expiry_notice: LifecycleMessageSchema,
    dependents_blocked_notice: LifecycleMessageSchema,
    progress_request: LifecycleMessageSchema,
    idle_reminder: LifecycleMessageSchema,
    no_report_blocker: LifecycleMessageSchema,
    ask_chase: LifecycleMessageSchema,
  }),
});
export const SettingsSchema = strict({ ok: Type.Literal(true), settings: LifecycleSettingsSchema });
export type LifecycleSettings = Static<typeof LifecycleSettingsSchema>;
export type DelegateSettings = LifecycleSettings["delegate"];
export type LifecycleMessage = Static<typeof LifecycleMessageSchema>;
type Placeholder = "assignment_id" | "worker" | "claimed_at" | "position";

/** Fills a configured message; an unknown placeholder is left as written. */
export function fill(
  message: LifecycleMessage,
  values: Partial<Record<Placeholder, string>>,
): LifecycleMessage {
  const apply = (text: string) =>
    text.replace(
      /\{(assignment_id|worker|claimed_at|position)\}/g,
      (token, name: Placeholder) => values[name] ?? token,
    );
  return { objective: apply(message.objective), body: apply(message.body) };
}
export const messageText = (message: LifecycleMessage) => `${message.objective}\n\n${message.body}`;
const report = { summary: text, evidence: Type.Array(text) };
export const ExecutionResultSchema = Type.Union([
  Type.Object({ ...report, outcome: Type.Literal("completed") }, { additionalProperties: false }),
  Type.Object(
    { ...report, outcome: Type.Literal("blocked"), blocker: text },
    { additionalProperties: false },
  ),
  // The TODO stays open until the Manager answers; blocker names what is awaited.
  Type.Object(
    { ...report, outcome: Type.Literal("held"), blocker: text },
    { additionalProperties: false },
  ),
]);
export type ExecutionResult = Static<typeof ExecutionResultSchema>;
// Model-facing parameters for report_execution_result. Flat on purpose: the Claude
// bridge (pi-claude-directsdk) strips top-level anyOf/oneOf/allOf and would send the
// model an empty schema. The union above is still enforced by parseExecutionResult.
const nonBlank = { minLength: 1, pattern: "\\S" } as const;
export const ExecutionResultParameters = Type.Object(
  {
    outcome: Type.Unsafe<"completed" | "blocked" | "held">({
      type: "string",
      enum: ["completed", "blocked", "held"],
      description:
        'Use "completed" only when the TODO goal is done and verified. Use "blocked" when it cannot be finished. Use "held" to keep the TODO open on purpose while you wait for the Manager. "blocked" and "held" also need blocker.',
    }),
    summary: Type.String({
      ...nonBlank,
      description: "What was done, or what stopped the TODO. One or two sentences.",
    }),
    evidence: Type.Array(Type.String(nonBlank), {
      description:
        "Concrete proof for the outcome: commands run, paths, URLs or output. Use [] when there is none.",
    }),
    blocker: Type.Optional(
      Type.String({
        ...nonBlank,
        description:
          'Required when outcome is "blocked" or "held": the specific missing input, decision or access. Omit when outcome is "completed".',
      }),
    ),
  },
  { additionalProperties: false },
);
export const WORKER_TYPES = ["coder", "researcher", "influencer", "ml", "marketer"] as const;
export type WorkerType = (typeof WORKER_TYPES)[number];
/** The worker types whose delegate settings declare models; the others never start delegated runs. */
export const DELEGATING_WORKER_TYPES: readonly WorkerType[] = ["coder", "researcher", "ml"];
/** Whether a worker type declares delegation; undefined for a value that is not a known worker type. */
export function declaresDelegation(value: unknown): boolean | undefined {
  if (!WORKER_TYPES.includes(value as WorkerType)) return undefined;
  return DELEGATING_WORKER_TYPES.includes(value as WorkerType);
}
/** The worker's own type; it claims only assignments made for this type. */
export function parseWorkerType(value: unknown): WorkerType {
  if (!WORKER_TYPES.includes(value as WorkerType))
    throw new Error(`BATTUTA_WORKER_TYPE must be one of: ${WORKER_TYPES.join(", ")}`);
  return value as WorkerType;
}
export function parseValue<T extends TSchema>(schema: T, value: unknown): Static<T> {
  if (!Value.Check(schema, value)) throw new Error("Invalid assignment value");
  return value;
}
const reportFields = new Set(["outcome", "summary", "evidence", "blocker"]);
const blank = (value: unknown) => typeof value !== "string" || !/\S/.test(value);
// Field-specific wording so the model knows exactly what to resend.
function reportProblem(value: unknown): string | undefined {
  if (typeof value !== "object" || value === null || Array.isArray(value))
    return "Report must be an object with outcome, summary, evidence and, when blocked, blocker.";
  const fields = value as Record<string, unknown>;
  const extra = Object.keys(fields).find((key) => !reportFields.has(key));
  if (extra !== undefined)
    return `Unknown report field "${extra}". Send only outcome, summary, evidence and, when blocked, blocker.`;
  if (fields.outcome === undefined) return 'outcome is required: send "completed" or "blocked".';
  if (!["completed", "blocked", "held"].includes(fields.outcome as string))
    return `outcome must be "completed" or "blocked"; got ${JSON.stringify(fields.outcome)}. Use "held" only to wait for the Manager.`;
  if (blank(fields.summary))
    return "summary is required: send a non-empty string saying what was done, or what stopped the TODO.";
  if (!Array.isArray(fields.evidence) || fields.evidence.some((item: unknown) => blank(item)))
    return "evidence is required: send an array of non-empty strings, or [] when there is none.";
  if (fields.outcome !== "completed") {
    if (blank(fields.blocker))
      return `blocker is required when outcome is "${fields.outcome as string}": send a non-empty string naming the missing input, decision or access.`;
  } else if ("blocker" in fields)
    return 'blocker is only allowed when outcome is "blocked" or "held": remove blocker from this completed report.';
  return undefined;
}
export function parseExecutionResult(value: unknown): ExecutionResult {
  const problem = reportProblem(value);
  if (problem) throw new Error(problem);
  const result = parseValue(ExecutionResultSchema, value);
  const values = [
    result.summary,
    ...result.evidence,
    ...(result.outcome === "completed" ? [] : [result.blocker]),
  ];
  if (values.some((text) => text.includes("\0")))
    throw new Error("Report text must not contain NUL");
  return result;
}
