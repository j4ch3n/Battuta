# Memory tool reference

Every tool returns `{ok: true, data}` or
`{ok: false, error: {code: invalid_request | backend_unavailable, message}}`.
Errors never include internal paths or raw exceptions.

## Read tools (`/mcp` and `/mcp/read`)

| Tool                          | Description                                                                                                                                                                                                                                           | Arguments                                                                                                                                                 | `data`                                                                                                                       |
| ----------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| `memory_search`               | Searches long-term memory and web passages for one `intent` with 1–3 `queries`. `project` boosts that project's memories without excluding others; each memory carries `scope: "chosen"` or `"other"`.                                                | `intent: string`, `queries: string[]`, `project?: string`, `hypothetical_note?: string`, `entities?: string[]`, `exclude?: string[]`, `limit?: int` (1–8) | `{status: "ok" \| "no_match", sources, project, results}`                                                                    |
| `memory_recall`               | `projects` alone returns each project's overview; with `query` it searches those projects, optionally narrowed by `types`; `query` alone searches everything. `limit` is the long-term output size, 1–30, default 10; ephemeral output is fixed at 4. | `projects?: string[]`, `types?: string[]`, `query?: string`, `limit?: int`, `rerank?: boolean`                                                            | `{status: "ok", memories: [{name, type, project, abstract, body, updated}]}` or `{status: "invalid", projects, types}`       |
| `memory_types`                | Lists memory types and when each is written, for choosing recall `types`.                                                                                                                                                                             | none                                                                                                                                                      | `{types: [{type, description}]}` (overview excluded)                                                                         |
| `memory_project_overview`     | Reads one project's overview.                                                                                                                                                                                                                         | `project: string`                                                                                                                                         | `{status: "ok", overview: {abstract, body, created}}`, `{status: "not_written"}`, or `{status: "unknown_project", projects}` |
| `memory_project_descriptions` | One-line descriptions of the requested (or all) projects; `null` when no overview exists yet.                                                                                                                                                         | `projects?: string[]`                                                                                                                                     | `{descriptions: {<project>: abstract or null}}`                                                                              |

For successful recall, `data` includes `results`: a ranked list of
`{source: "memory" | "ephemeral", score, item}` pairs, with `item` holding the
matched chunk. `memories` and `ephemeral` hold the same items by source.
`reranked` is `false` when retrieval similarity was used instead of the reranker.
`rerank: false` skips the reranker and returns retrieval scores.

`memory_rerank` (`/mcp` only) scores caller-chosen passages within `budget_ms`
(1–10000). It takes up to 10 `documents` and returns `{status: "ok", reranked,
scores}`, one score per document in order; `null` marks a document the budget or a
missing reranker left unscored.

`memory_search` (`/mcp` and `/mcp/read`) serves CoS's pre-turn recall sub-agent and the Manager. It takes
`intent` (required, what the turn is looking for; it labels the access log),
`queries` (1–3, each from a different perspective), a `hypothetical_note` (one
sentence written like the expected memory; optional, but the sub-agent always sends
one), `entities` (up to 5 names or ids, keyword match only),
an optional `project` (a score boost, not a filter; unknown names are ignored),
`exclude` (ids already shown), `limit` (1–8 memories, default 8) and `snippets` (`true` also
returns up to 2 saved snippets scoring at least 0.6 on vector similarity or matching an entity).
It returns `{status: "ok" | "no_match", sources, reranked, project, results, snippets}`: up to `limit` memories,
then up to 2 web passages that are not reranked. Each result is `{source: "memory" |
"ephemeral", id, via: "held" | "reranked" | "retrieved", score, item}`, memory items carrying
`{name, type, project, abstract, updated, heading, text}` and web items `{title, url, text}`.
`heading` is the matched section's heading. `reranked` is `true` when the reranker scored at least one
candidate, and `false` when it was unavailable or no candidate was reranked.
`no_match` means every source answered and nothing matched. See
[pre-turn recall](memory-service.md#pre-turn-recall) for how results are chosen.
Query responses include `sources: {memories: "ok" | "unavailable", ephemeral:
"ok" | "unavailable"}`, plus `snippets` when snippets were asked for. A failed source contributes no items, but the other
source's results remain available. Failure is not the same as no matches.
Ephemeral passages are global, so project and type filters do not remove them.
Project-only overview requests return no `results` and an empty `ephemeral`
array. Both endpoints expose these fields. Recall uses no language model.

`global` is a valid project for the owner's personal memories. Project names
match the `battuta-project` catalog, ignoring case and spacing.

## CoS tools (`/mcp` only)

| Tool                  | Description                                                                                                                                                                                                                                                                                                                                                                                                                                         | Arguments                                                       | `data`                                                                                                            |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| `memory_profile`      | Reads the owner card (the global overview).                                                                                                                                                                                                                                                                                                                                                                                                         | none                                                            | `{status: "ok", body}` or `{status: "not_written"}`                                                               |
| `memory_dream_start`  | Starts the nightly dream in the background, after the conversation is uploaded.                                                                                                                                                                                                                                                                                                                                                                     | none                                                            | `{status: "started"}` or `{status: "already_running"}`                                                            |
| `memory_dream_status` | Reports the current or last dream run.                                                                                                                                                                                                                                                                                                                                                                                                              | none                                                            | `{status: idle \| running \| succeeded \| failed, step, started_at, finished_at, last_success_at, error, report}` |
| `memory_health`       | Checks that the store is ready.                                                                                                                                                                                                                                                                                                                                                                                                                     | none                                                            | `{ready, projects}` (catalog size)                                                                                |
| `memory_forget`       | Only on the owner's confirmation or instruction. Marks memories obsolete: recall stops returning them, historical reads find them until the nightly dream deletes their files 30 days later, and there is no undo. An entry without `successor` is `forgotten`; with one, it is `superseded` by that active memory; an already-invalid entry is a `no-op`. Up to 25 entries per call is recommended; larger calls still run and return a `warning`. | `entries: [{slug, successor?}]`, `reason`, `owner_confirmation` | `{results: [{slug, result: forgotten \| superseded \| no-op, invalid_at, successor?}], message, warning?}`        |

`memory_forget` validates the whole call before writing and returns
`invalid_request` with no writes for malformed or blank arguments, repeated
slugs, a successor that is its own slug or also being forgotten, unknown slugs
(all listed), a missing or invalid successor, or a running dream. A write that
fails part-way returns `invalid_request` naming the entries already applied.
Each change appends `forget:<slug>` (`accepted`, with `action`, `invalid_at`,
`successor`, `reason`, `owner_confirmation`, `by: "cos"`) to
`dream-reports/decisions.md`; if that line cannot be written, the call stops
and adds `audit_missing`, `applied`, `not_processed` and `error` to the reply,
with the change still applied.

## CoS Pi tools

The CoS memory client registers these for CoS's model:

- `memory_search {intent, queries, project?}` and `memory_types`: the read tools above.
  `memory_search` is the model-facing search; CoS's pre-turn recall calls it with the snippet and exclusion options.
  `memory_recall` is served separately on `/mcp/read` and is not registered for the CoS model.
- `memory_dream {force_clear_lock?}`: take the dream lock, start the dream in
  the background and return `started` at once. It returns `already_running`
  while this CoS's dream runs, and `lock_found` with the lock's `pid` and
  `started_at` when a leftover lock exists; `force_clear_lock` deletes that lock
  first, after the owner confirms. When the run ends, the lock is deleted and the
  result is injected as a `memory-dream` message: `status`, `started_at`,
  `finished_at`, `uploaded`, `memories_written`, `consolidation` and
  `overviews_refreshed`, or `step` and `error` for a failed run.

CoS's MCP entry adds `memory_forget`, `memory_project_overview` and
`memory_project_descriptions` from the tables above.

## Archive upload

`POST /archive` with `content-type: application/x-ndjson`. Each line:

```json
{
  "entry_id": "…",
  "conversation_id": "…",
  "speaker": "owner",
  "text": "…",
  "timestamp": "2026-11-26T09:00:00+00:00"
}
```

`speaker` is `owner` or `cos`; `timestamp` carries the client's local offset,
which decides the archive day. The whole body is validated before anything is
written. Replies: 200 with `{ok: true, data: {days: {<day>: {received, appended,
duplicates}}}}`; 400 with the first bad line; 403 for a non-loopback host or
origin; 413 above 8 MiB; 415 for another content type.
