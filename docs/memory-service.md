# Memory operations

Battuta's long-term memory is one [agent-memory](https://github.com/tigerless-labs/agent-memory)
store served by `battuta-memory`. The store is a folder of markdown files and a
rebuildable index. CoS reads it, triggers the dream and, with the owner's
confirmation, can forget entries through `memory_forget`. A forget ends an
entry's validity, keeps the file and is audited in the decisions ledger; the
dream purges the file 30 days later. CoS also uses a model to select
relevant recalled context before replies.

## Service layout

The `battuta-memory` wheel (source in `memory-service/`) runs one process,
`battuta-memory serve` (`battuta-memory.service`). Its parent package, `service`,
loads the local Qwen embedding model once and hosts two equal servers on it:
`memory` (`/mcp`, `/mcp/read`, `/archive`, `/ephemeral/documents`) and `snippet` (`/snippet/mcp`).
`embedding` holds the embedder and model provisioning; each server binds its own
query instruction. `memory` and `snippet` never import each other or `service`;
the dream and `doctor` load the model directly because they run without the
server.

The default endpoint is `http://127.0.0.1:8901/mcp`.
`BATTUTA_MEMORY_HOST`, `BATTUTA_MEMORY_PORT`, and `BATTUTA_MEMORY_DATA_DIR`
override binding and storage; remote binding is unsupported.
`BATTUTA_MEMORY_DREAM_MODEL` selects only the nightly dream model. Recall uses no
language model: reranking runs on the local Qwen3 reranker. Only one server owns a data directory. Bots want the memory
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
| `ephemeral/`                                  | Temporary fetched text and its separate rebuildable search index                 |
| `dream.log`                                   | Output of the last dream worker runs                                             |

Every memory carries `fields.project`: a project name from `battuta-project list`
(as its file-name segment) or `global` for the owner's personal memories. The
server rejects writes to unknown projects and every overview write outside the
overview step. Back up the whole data directory with the server stopped; the
index can be deleted and is rebuilt from the files.

## Recall

Long-term candidates come from hybrid search: BM25 with the `cjk` tokenizer
(English and Chinese), plus local Qwen3-Embedding-0.6B vectors. `memory_recall`
maps its inputs:

| Input                | Result                                            |
| -------------------- | ------------------------------------------------- |
| `projects` only      | Each project's current overview                   |
| `projects` + `query` | Search within those projects (overviews excluded) |
| `query` only         | Search all projects                               |
| `types`              | Narrows any of the above                          |

Unknown projects or types return `status: invalid` with the valid lists.

### Pre-turn recall

Before each reply CoS builds the pre-turn context within a 12-second budget:

1. Messages too short to carry meaning (`ok`, `thanks`, `好的`) skip recall, and the
   previous context stays. Letters and digits count once, CJK characters three
   times; below 9 the message is skipped.
2. The recall sub-agent reads the last three owner turns with the assistant replies
   between them (the current message last, channel metadata such as `[telegram]`,
   `[time]` and `[reply|from:…]` removed, at most 4,000 characters) and the project
   list. It runs on the session's model with one tool, `memory_search`, and makes at
   most two searches. Each search takes queries from deliberately different
   perspectives (the owner's label, what the memory would contain, the situation it
   came from) and a hypothetical note, because a memory is often stored in words the
   owner never used. The searches are the main search and, only when the first
   results do not cover the intent, a supplement. It may also decide no memory is needed, and then the
   previous context stays. No model turn follows the second search.
3. Every result of those searches is shown, at most 8 memories, 2 web passages and
   2 snippets per turn. The supplement's results come first. Snippets are searched
   with the same queries, note and entities through `snippet_find`, for owner
   messages only. Each source is its own section of the context (long-term
   memories, web passages, snippets); a source with no results leaves no section.
4. When the sub-agent's model fails or sends no valid search, the current message is
   searched once directly. A memory service failure or the deadline is reported as
   unavailable memory, never as no matches.

Only the newest pre-turn context stays in the conversation. The owner card
(global overview plus one line per project) is injected at session start and after
compaction.

`memory_search` runs each query and the hypothetical note through hybrid search, and
the entity names through keyword search only, scored as a single-channel match on
the fused scale so all lists share one scale. Each memory keeps its best score
across the lists and remembers which query, note or entity list gave it. `project`
multiplies that project's scores by 1.2 without hiding other projects; overviews are
never returned and `exclude` drops ids already shown. The top 5 memories are held as
retrieved. Each of the next 3 is reranked against the text that found it joined with
the hypothetical note (the note alone when the note found it), not against `intent`,
so a badly worded intent cannot cut a memory that another perspective found. Those
scoring at least 0.1 fill the rest of `limit`. The reranker reads at most 800
characters of each memory, and all rerank pairs of one search are scored in rank
order within a shared 2.5-second budget, so the lowest-ranked go unscored when it
runs out. Only returned memories are written to the access log, with the intent as
the query.

Web passages and snippets are never reranked. Neither store has a keyword index, so
BM25 runs over the rows their vector scan already loads (the same tokenizer and
stopwords as long-term search), fused with the vector rank per query; entity names
match by keyword only. Each passage or snippet keeps its best score across queries,
and a snippet counts once at its best entry. One qualifies when its vector
similarity reaches 0.6 or it matches an entity name; a plain keyword match improves
its rank but does not qualify it. At most 2 of each are returned per search.

The rest of this section describes `memory_recall`, which the model calls directly.

Every query searches long-term memory and the ephemeral index concurrently. Each
search returns twice its output size: long-term returns `2 × limit` matched chunks
(`limit` is the long-term output, 5 for CoS's pre-turn recall, 10 by default), and
ephemeral returns 8 chunks. The local Qwen3-Reranker-0.6B model scores each
query–chunk pair once, so both sources share one scale.

- Long-term scores are adjusted for recency in log-odds space:
  `sigmoid(logit(p) + log(r))`, where `r` is the agent-memory recency factor
  (180-day half-life, floor 0.25). Memory weight is not applied.
- Ephemeral chunks are short-term, so recency does not apply.
- Output: long-term returns `limit` chunks. Ephemeral returns 4, spread across
  source documents: each document may contribute at most `ceil(4 / documents)`,
  and unused slots go to the best remaining chunks.
- Response `results` is the merged list of `{source, score, item}` pairs, sorted
  by score. `memories` and `ephemeral` hold the same items by source.

If the reranker is unavailable or fails, the same pool is ranked by retrieval
similarity instead: fused relevance for long-term and cosine similarity for
ephemeral, with no recency. The response then carries `reranked: false`. The
service logs the fallback without query or page text.

Project and type filters constrain only long-term search. Ephemeral passages
belong to the global scope, so they are always included. The response reports
each source as `ok` or `unavailable`, preserving the other source's results on
failure. An unavailable source is not treated as having no matches.
`memory_recall` never calls a language model, so its latency is the search plus
one reranker pass per candidate.

CoS and Spark capture successful textual direct `fetch_content` results into
the ephemeral store, including authenticated results. Credentials, headers,
cookies, fragments and sensitive URL query values are not retained as metadata.
Capture failures are reported alongside the original tool result. Search
background fetches are not captured. Capture uses only the result the web-access
plugin returns by default (`structuredContent.urls`). It does not read the
plugin's cache or any other private format. Answer-mode results are generated
answers rather than original pages, so they are reported as unavailable and not
stored. Extract-mode results are captured only when the result carries original
page text.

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
| `distill`      | For each archive day past its watermark, the model proposes memories; the store validates and writes them                  |
| `consolidate`  | The library's review merges, supersedes, or reweights memories; overview targets and cross-project proposals are dropped   |
| `overview`     | For each project whose memories changed (and `global`), the model writes a new overview that supersedes the previous one   |
| `housekeeping` | Delete memories retired more than 30 days ago with their index rows and empty folders; reports obsolete and deleted counts |

Only one dream runs at a time; a second start reports `already_running`. A crashed
worker shows as `failed` on the next status read. A failed dream leaves
`last_success_at` unchanged, so the next run re-uploads the same window and
continues from the distill watermarks. Read `dream.log` for the cause.

After all dream steps succeed, the ephemeral generation is detached and cleared;
raw fetched pages are not sent to the dream. A failed dream retains them. A
capture made during the dream may be cleared if it precedes the detach. Recovery
finishes or reverses an interrupted detach based on the recorded dream status.
Physical cleanup after success may be retried on startup.

## Endpoints

| Endpoint                    | Clients                    | Tools                                                                                         |
| --------------------------- | -------------------------- | --------------------------------------------------------------------------------------------- |
| `/mcp`                      | CoS memory client, CoS MCP | All, including `memory_profile`, `memory_dream_start`, `memory_dream_status`, `memory_health` |
| `/mcp/read` (stateless)     | Manager, `battuta-project` | `memory_recall`, `memory_types`, `memory_project_overview`, `memory_project_descriptions`     |
| `POST /archive`             | CoS memory client          | NDJSON conversation upload, at most 8 MiB, loopback only                                      |
| `POST /ephemeral/documents` | CoS and Spark capture      | Internal textual source capture, at most 9 MiB per request, loopback only                     |
| `/snippet/mcp` (stateless)  | CoS snippet extension      | `snippet_add`, `snippet_search`, `snippet_find`, `snippet_read`, `snippet_rebuild`            |

CoS's MCP entry uses `/mcp` but exposes only `memory_forget`,
`memory_project_overview` and `memory_project_descriptions`; the CoS memory
client already provides `memory_recall` and `memory_types`. CoS calls
`memory_forget` only on the owner's confirmation or instruction. Manager stays
read-only on `/mcp/read`.

See the [tool reference](memory-tools.md) for arguments and results.

## Snippets

Snippets are long-term sources the owner asked CoS to keep. They are stored
separately from memory entries and from ephemeral documents; the dream and
`memory_recall` never read them. They are served at `/snippet/mcp` on the
embedder the parent already loaded.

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
completion on CoS's model. The pre-turn recall uses `snippet_find` instead of
`snippet_search`: several queries and entity names at once, keyword plus vector, as
described under [pre-turn recall](#pre-turn-recall).
