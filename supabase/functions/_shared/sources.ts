// The one sources contract for agent mail and assignments, as plain JSON Schema so both
// TypeBox (agent-mail) and zod (Edge Functions) can use it. Keep this file free of imports.
const text = (description: string, maxLength: number) =>
  ({ type: "string", minLength: 1, maxLength, pattern: "\\S", description }) as const;
const origin = text(
  "Original URL or absolute file path; the fallback when an id has expired.",
  2000,
);
const title = text("Short title.", 300);
const cached = <K extends string>(kind: K, description: string) =>
  ({
    type: "object",
    properties: { kind: { const: kind }, id: text(description, 200), origin, title },
    required: ["kind", "id", "origin"],
    additionalProperties: false,
  }) as const;
const located = <K extends string>(kind: K) =>
  ({
    type: "object",
    properties: { kind: { const: kind }, origin, title },
    required: ["kind", "origin"],
    additionalProperties: false,
  }) as const;
const assignmentId = { type: "string", pattern: "^[0-9a-f]{8}$" } as const;
export const ASSIGNMENT_FILE_PATH = "^assignment-files/assignments/[0-9a-f]{8}/[A-Za-z0-9._-]+$";

// Things the recipient can read instead of fetching, converting or uploading again.
export const SOURCE_SCHEMA = {
  anyOf: [
    cached(
      "web_cache",
      "pi-web-access responseId; readable only by the bot that fetched it, for about an hour.",
    ),
    cached(
      "doc_cache",
      "Document service doc_id; readable on this host with doc_job, kept for 14 days.",
    ),
    cached(
      "snippet",
      "Saved snippet id; origin is the absolute path of its vault note, readable on this host.",
    ),
    located("url"),
    located("file"),
    {
      type: "object",
      properties: {
        kind: { const: "assignment_file" },
        id: {
          type: "string",
          maxLength: 400,
          pattern: ASSIGNMENT_FILE_PATH,
          description:
            "The file's path as upload or list_assignment_files returned it; download it with download_assignment_file({ path }).",
        },
        assignment_id: { ...assignmentId, description: "The assignment the file was uploaded to." },
        title,
      },
      required: ["kind", "id", "assignment_id"],
      additionalProperties: false,
    },
  ],
} as const;
export const SOURCES_SCHEMA = {
  type: "array",
  items: SOURCE_SCHEMA,
  maxItems: 20,
  description:
    "Pages, documents and files the work relies on, so the recipient reads them instead of reproducing them.",
} as const;

type Cached = {
  kind: "web_cache" | "doc_cache" | "snippet";
  id: string;
  origin: string;
  title?: string;
};
type Located = { kind: "url" | "file"; origin: string; title?: string };
type AssignmentFile = {
  kind: "assignment_file";
  id: string;
  assignment_id: string;
  title?: string;
};
export type SourceValue = Cached | Located | AssignmentFile;

/** JSON Schema cannot compare fields: an assignment file's path must name its assignment. */
export const sourceMatchesAssignment = (source: SourceValue) =>
  source.kind !== "assignment_file" || source.id.split("/")[2] === source.assignment_id;
