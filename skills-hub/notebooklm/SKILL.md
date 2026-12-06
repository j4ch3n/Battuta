---
name: notebooklm
description: Use when learning a subject from sources over time, or when understanding must build across a growing body of material. NotebookLM keeps sources, grounded answers with citations, and generated study outputs together, so it suits durable learning and returning to accumulated research through the notebooklm MCP tools.
---

# NotebookLM

Use the `notebooklm` MCP tools for learning that builds over time. A notebook keeps the sources,
the grounded answers, and the study outputs together, so later questions start from what is
already understood. Ordinary web search and direct source reading remain better for a single fact
or a current event that no accumulated material needs to answer.

## Choose the mode

- **Quick answer:** a single question that does not add to a body of understanding. Use ordinary
  search and direct source reading.
- **Study:** material the learner will keep working with. Create or reuse a notebook, add the
  sources, and ask grounded questions there, so each answer rests on the same sources.
- **Long or difficult study:** many sources, heavy synthesis, or long generation. Run it as a
  delegated research task rather than inline, and report the notebook and source IDs back with the
  findings.

## Operate notebooks and sources

1. Find the notebook first with `notebook_list`. Create one with `notebook_create` only when no
   existing notebook fits the requested study.
2. Add each source with `source_add`, keep the returned source ID, and call `source_wait` for every
   added source. Do not ask questions or generate outputs until each source reports ready.
3. Ask with `chat_ask` against the notebook ID. Use `chat_start` and `chat_status` for long
   answers, and `chat_cancel` only for a request the requester made.
4. Read sources with `source_read` and `source_search` when a claim needs the original text.
5. For `research_start` runs that overlap, track each by its research run ID through `research_status`
   and import results with `research_import`.
6. Pass explicit notebook and source IDs on every call. Do not rely on a "current" notebook.

## Studio outputs and media

- Start a generation with `studio_generate`, poll `studio_status` until it finishes, then fetch the
  exact item with `studio_download` into a file path.
- Hand the downloaded file to the `artifacts` skill to view or share it. Embed it unchanged; do not
  edit, re-encode or republish the media.
- If a media reference is missing or expired, report it as a retrieval limit. Do not reconstruct the
  content.
- `studio_list` and `studio_retry` identify and rerun existing outputs.

## Confirm before changing or deleting

Ask the owner before any of these, unless they already asked for exactly that action:

- deleting a notebook, source, note, or studio output (`notebook_delete`, `source_delete`,
  `studio_delete`);
- removing or changing sharing (`share_remove_user`, `share_set_access`, `share_set_user`);
- cancelling a research run (`research_cancel`);
- generating long outputs, since they can take minutes and count against rate limits.

Ask once with the exact target named, then carry out only what was approved.

## Verify and report

- NotebookLM answers and discovered sources are not authoritative. Check important or current claims
  against the original source and, where needed, outside evidence.
- Distinguish quoted source text from generated interpretation in every finding.
- Report each finding with its notebook ID and source IDs, so the requester can reopen it.

## Authentication and credentials

- Do not try to log in or repair authentication. If a tool reports an authentication failure, stop
  and report it; the operator re-copies the login state.
- Never print, log, or store login material, cookies or tokens.
