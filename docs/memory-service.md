# Memory operations

Battuta's long-term memory is one [agent-memory](https://github.com/tigerless-labs/agent-memory)
store served by `battuta-memory`. The store is a folder of markdown files and a
rebuildable index. CoS reads it, triggers the dream and, with the owner's
confirmation, forgets entries through `memory_forget`. A forget ends an entry's
validity and keeps the file for audit; the dream purges it 30 days later. Before
replies, CoS uses a model to select relevant recalled context.

## Service layout

The `battuta-memory` wheel (source in `memory-service/`) runs one process,
`battuta-memory serve` (`battuta-memory.service`). It loads the local Qwen
embedding model once and hosts two servers on it: `memory` (`/mcp`, `/mcp/read`,
`/archive`, `/ephemeral/documents`) and `snippet` (`/snippet/mcp`). The servers
never import each other. The dream and `doctor` load the model directly because
they run without the server.

The default endpoint is `http://127.0.0.1:8901/mcp`. `BATTUTA_MEMORY_HOST`,
`BATTUTA_MEMORY_PORT` and `BATTUTA_MEMORY_DATA_DIR` override binding and storage;
remote binding is unsupported. `BATTUTA_MEMORY_DREAM_MODEL` selects only the
nightly dream model. Recall uses no language model. Only one server owns a data
directory. Bots want memory but do not require it: a memory failure must not stop
conversations. Diagnose with `journalctl --user -u battuta-memory`.

CoS and the service read the catalog with `battuta-project list --json`. The CLI
must be on `PATH` with `LINEAR_API_TOKEN` set, even though local listing does not
contact Linear. Workers have no memory connection; their context arrives through
assignments.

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
| `ephemeral/`                                  | Temporary fetched text and its separate rebuildable search index                 |
| `dream.log`                                   | Output of the last dream worker runs                                             |

Every memory carries `fields.project`: a project name from `battuta-project list`
or `global` for the owner's personal memories. The server rejects writes to
unknown projects and every overview write outside the overview step. Back up the
whole data directory with the server stopped; the index can be deleted and is
rebuilt from the files.

## Recall

Long-term candidates come from hybrid search: BM25 with the `cjk` tokenizer
(English and Chinese) plus local Qwen3-Embedding-0.6B vectors. `memory_recall`
maps `projects` alone to each project's overview, `projects` with `query` to a
search within those projects, and `query` alone to a search of all projects;
`types` narrows any of these. Unknown projects or types return `status: invalid`.
The full contract is in the [tool reference](memory-tools.md).

### Pre-turn recall

Before each reply CoS builds the pre-turn context within a **12-second budget**
that covers the sub-agent's model turns, its searches and the reranking inside
them. The reply must not wait on memory for longer than that.

1. **Skip rule.** A message below **weight 9** skips recall and the previous
   context stays. Letters and digits weigh 1 and CJK characters weigh 3, because a
   CJK character carries about as much meaning as a short word. So `ok` and
   `thanks` skip, and `好的` skips too.
2. **Recall sub-agent.** It reads the last three owner turns with the assistant
   replies between them (current message last, channel metadata removed, at most
   4,000 characters) and the project list. It has one tool, `memory_search`, and
   at most **two searches**. Each search takes queries from different perspectives
   (the owner's label, what the memory would contain, the situation it came from)
   and a hypothetical note. Rationale: a memory is often stored in words the owner
   never used, so one phrasing misses it. The second search is a supplement, made
   only when the first results do not cover the intent. The sub-agent may decide no
   memory is needed, and then the previous context stays. No model turn follows the
   second search.
3. **What is shown.** Every result of those searches is shown, capped at 8
   memories, 2 web passages and 2 snippets per turn. The supplement's results come
   first. Each memory returns its full body when the body fits **1,500 characters**;
   a longer one returns its matched section, clipped to that limit. The whole block
   is held to a **4,000-character budget**, spent in source order (memories, web,
   snippets). A line that does not fit is left out whole, never cut. Rationale: the
   block is read on every reply, so the budget bounds prompt size, while the
   per-memory limit keeps one long file from using it all. Snippets are searched
   with the same queries, note and entities, by default. Mail and scheduled prompts opt out. Each source is
   its own section; a source with nothing to show leaves no heading.
4. **Fallback.** If the sub-agent's model fails or sends no valid search, the
   current message is searched once directly. A memory service failure or the
   deadline is reported as unavailable memory, never as no matches.

Only the newest pre-turn context stays in the conversation. The owner card (global
overview plus one line per project) is injected at session start and after
compaction.

### How `memory_search` ranks

Each query and the note run through hybrid search; entity names run through
keyword search only. All lists are scored on one fused scale so they can be
compared. Each memory keeps its best score and remembers the perspective that found
it. A project's matches get a score boost, but other projects are not hidden.
Recency then softens each score toward newer memories. Recency is the library's
age factor (half-life 180 days, floor 0.25); the score keeps `1 - 0.5 × (1 - recency)` of
itself, so a memory at the floor keeps 62.5%. Rationale: a strong older match still
outranks a weak new one. The adjustment runs before the top-5 cut, so held memories
and the reranked pool follow the same order.
Overviews are never returned, and `exclude` drops ids already shown.

- **Held:** the top 5 memories are kept as retrieved. Rationale: the strongest
  candidates should not depend on the reranker.
- **Reranked:** the next 3 are scored against the text that found them, joined with
  the note, not against the intent. Rationale: a badly worded intent cannot cut a
  memory that another perspective found. A reranked memory is kept only at a
  reranker score of **0.1 or higher**. The threshold applies only when the reranker
  ran, because retrieval similarity is on a different scale.
- **Reranker input:** the reranker reads only the first **800 characters** of each
  candidate. That window is separate from what is returned, so a memory can be
  ranked on its opening and shown in full. Rationale: the reranker's cost grows
  with passage length.
- **Rerank budget:** reranking shares one **2.5-second budget** per search, and
  lower-ranked candidates go unscored when it runs out. This keeps the 12-second
  turn budget intact.

Web passages and snippets are never reranked. Neither store has a keyword index,
so BM25 runs over the rows their vector scan already loads, fused with the vector
rank per query. A passage or snippet qualifies at vector similarity **0.6** or
higher, or by an entity match. A keyword match alone improves its rank but does not
qualify it. Rationale: 0.6 is above most unrelated snippets on recall probes. Only
returned memories are written to the access log.

### `memory_recall`

The model-facing `memory_recall` runs long-term and ephemeral searches concurrently
and reranks every query–chunk pair once with the local Qwen3-Reranker-0.6B, so both
sources share one scale. Long-term scores are adjusted for recency; ephemeral
chunks are short-term and are not. Ephemeral passages are not filtered by project
and are always included. Each source reports `ok` or `unavailable`, and an
unavailable source is never treated as having no matches. If the reranker fails,
results are ranked by retrieval similarity with `reranked: false` and no recency.
The call never invokes a language model. Arguments and result shape are in the
[tool reference](memory-tools.md).

CoS and Spark capture successful textual direct `fetch_content` results into the
ephemeral store, including authenticated ones. Source URLs keep no fragment, and
sensitive query values are redacted; credentials are never recorded. Answer-mode
results are generated rather than original pages, so they are not stored. Extract
results are stored only when they carry original page text.

## Nightly dream

To pause dreams, pause the system-owned `battuta-memory-dream` job in
[Herald](herald-service.md) (`herald_update_job` with `enabled: false`).

Herald's `battuta-memory-dream` job (`nightly-memory-dream` drill) asks CoS to call
`memory_dream` at 05:30. The tool:

1. reads `memory_dream_status` and computes the window: from local midnight of the
   last successful dream, or 14 days back on the first run;
2. extracts owner messages and owner-visible CoS text from CoS's session files in
   that window (silent turns, failed turns, tool output and injected memory are
   skipped) and uploads them to `POST /archive`; the server dedupes by entry id;
3. calls `memory_dream_start` and polls `memory_dream_status` until the worker ends.

These steps run in the background, so CoS keeps answering. The tool creates
`/tmp/battuta-memory-dream.lock` (`{pid, started_at}`) first and returns at once.
When the run ends, successfully or not, it deletes the lock and injects the result
into CoS as a `memory-dream` message. A lock left by a CoS that stopped mid-run is
reported as `lock_found`; CoS asks the owner whether to clear it and rerun. The
window starts at the last run's `started_at`, so conversation held during a dream
is uploaded by the next one.

The worker (`battuta-memory dream run`, a detached process) runs five steps,
recorded in `battuta-dream.json` as `step`:

| Step           | Work                                                                                                                       |
| -------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `catalog`      | Refresh the project catalog from `battuta-project list --json`                                                             |
| `distill`      | For each archive day past its watermark, the model proposes memories; the store validates and writes them                  |
| `consolidate`  | The library's review merges, supersedes, or reweights memories; overview targets and cross-project proposals are dropped   |
| `overview`     | For each project whose memories changed (and `global`), the model writes a new overview that supersedes the previous one   |
| `housekeeping` | Delete memories retired more than 30 days ago with their index rows and empty folders; reports obsolete and deleted counts |

Only one dream runs at a time; a second start reports `already_running`. A crashed
worker shows as `failed` on the next status read. A failed dream leaves
`last_success_at` unchanged, so the next run re-uploads the same window and
continues from the distill watermarks. Read `dream.log` for the cause.

After all steps succeed, the ephemeral generation is detached and cleared; raw
fetched pages are never sent to the dream. A failed dream keeps them. Recovery
finishes or reverses an interrupted detach based on the recorded dream status, and
physical cleanup may be retried on startup.

## Endpoints

| Endpoint                    | Clients                    | Tools                                                                                                      |
| --------------------------- | -------------------------- | ---------------------------------------------------------------------------------------------------------- |
| `/mcp`                      | CoS memory client, CoS MCP | All, including `memory_profile`, `memory_dream_start`, `memory_dream_status`, `memory_health`              |
| `/mcp/read` (stateless)     | Manager, `battuta-project` | `memory_search`, `memory_recall`, `memory_types`, `memory_project_overview`, `memory_project_descriptions` |
| `POST /archive`             | CoS memory client          | NDJSON conversation upload, at most 8 MiB, loopback only                                                   |
| `POST /ephemeral/documents` | CoS and Spark capture      | Internal textual source capture, at most 9 MiB per request, loopback only                                  |
| `/snippet/mcp` (stateless)  | CoS snippet extension      | `snippet_add`, `snippet_read`, `snippet_rebuild`                                                           |

CoS's MCP entry uses `/mcp` but exposes only `memory_forget`,
`memory_project_overview` and `memory_project_descriptions`; the CoS memory client
already provides `memory_search` and `memory_types`. CoS calls `memory_forget` only
on the owner's confirmation or instruction. Manager stays read-only on `/mcp/read`.
See the [tool reference](memory-tools.md) for arguments and results.

## Snippets

Snippets are long-term sources the owner asked CoS to keep. They are stored apart
from memory entries and ephemeral documents, and the dream and `memory_recall`
never read them.

- **Notes are the record:** `$OBSIDIAN_FOLDER/snippet/<slug>.md`, with YAML
  frontmatter and `## Summary`, `## Source` and `## Content` sections. Saving the
  same origin again replaces its note. Without `OBSIDIAN_FOLDER`, `snippet_add`
  fails and nothing is indexed.
- **The index** is `~/.battuta/snippet/index.db` (SQLite) and can be rebuilt from
  the notes with `snippet_rebuild`.
- **Search** is not a tool. Snippets reach CoS only through pre-turn recall, which
  gets them from `memory_search` by default, as described
  under [pre-turn recall](#pre-turn-recall). CoS can open a snippet it saw in that
  context with `snippet_read`; there is no model-facing snippet search.
