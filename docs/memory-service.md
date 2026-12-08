# Memory operations

Battuta's long-term memory is one [agent-memory](https://github.com/tigerless-labs/agent-memory)
store served by `battuta-memory`. The store is a folder of markdown files and a
rebuildable index. CoS reads it, triggers the dream and, with the owner's
confirmation, can forget entries through `memory_forget`. A forget ends an
entry's validity, keeps the file and is audited in the decisions ledger; the
dream purges the file 30 days later. All
model work happens in the dream, which runs Claude Code.

## Service layout

The `battuta-memory` wheel (source in `memory-service/`) runs one process,
`battuta-memory serve` (`battuta-memory.service`). Its parent package, `service`,
loads the local Qwen embedding model once and hosts two equal servers on it:
`memory` (`/mcp`, `/mcp/read`, `/archive`) and `snippet` (`/snippet/mcp`).
`embedding` holds the embedder and model provisioning; each server binds its own
query instruction. `memory` and `snippet` never import each other or `service`;
the dream and `doctor` load the model directly because they run without the
server.

The default endpoint is `http://127.0.0.1:8901/mcp`.
`BATTUTA_MEMORY_HOST`, `BATTUTA_MEMORY_PORT`, and `BATTUTA_MEMORY_DATA_DIR`
override binding and storage; remote binding is unsupported.
`BATTUTA_MEMORY_DREAM_MODEL` selects the Claude Code dream model (default
`claude-haiku-5-5`). Only one server owns a data directory. Bots want the memory
unit but do not require it: memory failure must not stop conversations.
Use `journalctl --user -u battuta-memory` for diagnostics.

CoS and the service read the catalog using `battuta-project list --json`.
The CLI must be on `PATH` with `LINEAR_API_TOKEN` set, even though local listing
does not contact Linear. Workers have no memory connection; their context
arrives through assignments.

## Storage

Under `BATTUTA_MEMORY_DATA_DIR` (default `~/.battuta/memory/`):

| Path                                          | Contents                                                                         |
| --------------------------------------------- | -------------------------------------------------------------------------------- |
| `store/<type>/*.md`                           | One memory per file: front matter (fields, links, weight, timestamps) and a body |
| `store/MEMORY.md`                             | The library's index of current memories                                          |
| `store/archive/sessions/cos-YYYY-MM-DD.jsonl` | Append-only Owner ↔ CoS conversation, one file per local day                     |
| `store/schemas/*.toml`                        | The eleven memory types; copied from the package on first start                  |
| `store/.index/`                               | Search index (BM25 and vectors); rebuildable from the files                      |
| `store/.state/`                               | Locks, distill watermarks, `battuta-catalog.json`, `battuta-dream.json`          |
| `dream.log`                                   | Output of the last dream worker runs                                             |

Every memory carries `fields.project`: a project name from `battuta-project list`
(as its file-name segment) or `global` for the owner's personal memories. The
server rejects writes to unknown projects and every overview write outside the
overview step. Back up the whole data directory with the server stopped; the
index can be deleted and is rebuilt from the files.

## Recall

Hybrid search: BM25 with the `cjk` tokenizer (English and Chinese), plus local
Qwen3-Embedding-0.6B vectors, combined with memory weight and recency decay.
`memory_recall` maps its inputs:

| Input                | Result                                            |
| -------------------- | ------------------------------------------------- |
| `projects` only      | Each project's current overview                   |
| `projects` + `query` | Search within those projects (overviews excluded) |
| `query` only         | Search all projects                               |
| `types`              | Narrows any of the above                          |

Unknown projects or types return `status: invalid` with the valid lists. CoS
recalls once before each reply to an owner message, with an unscoped query built
from that message, and injects only the newest result as context. The owner card
(global overview plus one line per project) is injected at session start and after
compaction.

## Nightly dream

To pause dreams, pause the system-owned `battuta-memory-dream` job in
[Herald](herald-service.md) (`herald_update_job` with `enabled: false`).

Herald's `battuta-memory-dream` job (`nightly-memory-dream` drill) asks CoS to
call `memory_dream` at 05:30. The tool:

1. reads `memory_dream_status` and computes the window: from local midnight of the
   last successful dream, or 14 days back on the first run;
2. extracts owner messages and owner-visible CoS text from CoS's session files
   in that window (silent/comment-only and failed CoS turns, tool output, and
   injected memory are skipped) and uploads them to `POST /archive`;
   the server dedupes by entry id;
3. calls `memory_dream_start` and polls `memory_dream_status` until the worker ends.

Steps 1 to 3 run in the background, so CoS keeps answering during the dream. The
tool first creates `/tmp/battuta-memory-dream.lock` (`{pid, started_at}`) and
returns at once. When the run ends, successfully or not, it deletes the lock and
injects the result into CoS as a `memory-dream` message that starts a turn. A lock
left by a CoS that stopped mid-run is reported as `lock_found`; CoS asks the owner
whether to clear it and rerun. The window starts at the last run's `started_at`,
so conversation held during a dream is uploaded by the next one.

The worker (`battuta-memory dream run`, a detached process) runs five steps,
recorded in `battuta-dream.json` as `step`:

| Step           | Work                                                                                                                       |
| -------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `catalog`      | Refresh the project catalog from `battuta-project list --json`                                                             |
| `distill`      | For each archive day past its watermark, Claude Code proposes memories; the store validates and writes them                |
| `consolidate`  | The library's review merges, supersedes, or reweights memories; overview targets and cross-project proposals are dropped   |
| `overview`     | For each project whose memories changed (and `global`), Claude Code writes a new overview that supersedes the previous one |
| `housekeeping` | Delete memories retired more than 30 days ago with their index rows and empty folders; reports obsolete and deleted counts |

Only one dream runs at a time; a second start reports `already_running`. A crashed
worker shows as `failed` on the next status read. A failed dream leaves
`last_success_at` unchanged, so the next run re-uploads the same window and
continues from the distill watermarks. Read `dream.log` for the cause.

## Endpoints

| Endpoint                   | Clients                    | Tools                                                                                         |
| -------------------------- | -------------------------- | --------------------------------------------------------------------------------------------- |
| `/mcp`                     | CoS memory client, CoS MCP | All, including `memory_profile`, `memory_dream_start`, `memory_dream_status`, `memory_health` |
| `/mcp/read` (stateless)    | Manager, `battuta-project` | `memory_recall`, `memory_types`, `memory_project_overview`, `memory_project_descriptions`     |
| `POST /archive`            | CoS memory client          | NDJSON conversation upload, at most 8 MiB, loopback only                                      |
| `/snippet/mcp` (stateless) | CoS snippet extension      | `snippet_add`, `snippet_search`, `snippet_read`, `snippet_rebuild`                            |

CoS's MCP entry uses `/mcp` but exposes only `memory_forget`,
`memory_project_overview` and `memory_project_descriptions`; the CoS memory
client already provides `memory_recall` and `memory_types`. CoS calls
`memory_forget` only on the owner's confirmation or instruction. Manager stays
read-only on `/mcp/read`.

See the [tool reference](memory-tools.md) for arguments and results.

## Snippets

Snippets are sources the owner asked CoS to keep, stored apart from memory: the
dream and `memory_recall` never read them. They are served at `/snippet/mcp`
on the embedder the parent already loaded.

- **Notes** are the record: `$OBSIDIAN_FOLDER/snippet/<slug>.md`, with YAML
  frontmatter (`id`, `title`, `origin`, `doc_id`, `saved`, `summary`,
  `useful_when`, `tags`) and `## Summary`, `## Source` and `## Content`
  sections. The id is the first 12 hex characters of the origin's SHA-256, so
  saving the same origin again replaces the note; a different origin with the
  same title gets the id appended to its file name. Without `OBSIDIAN_FOLDER`,
  `snippet_add` fails and nothing is indexed.
- **Index**: `~/.battuta/snippet/index.db` (SQLite), rebuildable from the notes
  with `snippet_rebuild`. Each snippet has one vector per useful-when line, one
  for the summary and one per content chunk (400 tokens plus 50 of overlap by
  default; chunk size and overlap together must stay below the model's 512).
- **Search** embeds the query as `Instruct: Reference notes useful in the given
conversation situation\nQuery: <text>` and scores each snippet by its best
  entry; `exact` matches a quote or name in the content instead.

CoS's snippet extension drafts the title, summary and useful-when lines with one
completion on CoS's model, and before each owner message searches snippets,
adding a hidden context only when the best score clears its threshold.
