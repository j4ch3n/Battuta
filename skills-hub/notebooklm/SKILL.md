---
name: notebooklm
description: Use when the owner is learning a topic from several sources they will return to, such as papers, reports or books, a new domain built up over sessions, or accumulated research turned into study material like summaries, slides, audio or quizzes. Not for one-off facts, current events or quick web lookups.
---

# NotebookLM

NotebookLM keeps the sources for a topic in one notebook and answers from them, with citations, so
understanding builds across sessions instead of starting over. It can also turn those sources into
study outputs. Use the `notebooklm` MCP tools. Read each tool's schema for its parameters.
Keep every notebook, source, research run and studio output ID from the results, and pass
explicit IDs on each call.

## Operating rules

1. Find the notebook with `notebook_list`. Create one with `notebook_create` only when no existing
   notebook fits the study.
2. Add sources with `source_add`, keep each source ID, and call `source_wait` for every source.
   Ask questions or generate outputs only after each source reports `ready`. The add result has
   no status of its own.
3. Ask with `chat_ask` against the notebook. Use `chat_start` and `chat_status` for long answers.
   Ask only when all sources the answer needs are ready.
4. Treat the returned `references` as the citations for a claim. Read `source_read` or
   `source_search` when a claim needs the original text.
5. Keep the notebook and source IDs with every finding, so the requester can reopen them.

## Deep research

Deep research can run for 15–30 minutes or more. Start it with `research_start` and keep the
research run ID. Track it with `research_status`. Import its sources with `research_import` when the
run completes; importing needs no confirmation. Wait for each imported source to be `ready` before
asking questions about it. For overlapping runs, always pass the run ID.

Use `research_cancel` only for a run the requester asked to stop, and report the final status.

## Studio outputs

Studio outputs are generated from the notebook's sources:

- Start a generation with `studio_generate`. Supported outputs include slide decks, audio, video,
  infographics, reports, mind maps, data tables, quizzes and flashcards. Use the schema for the
  options each type accepts, such as format or style.
- Poll `studio_status` until the item is `completed`. Proceed only on `completed`; `failed` and
  `removed` items are not usable. A `not_found` result may be a short listing delay.
- Fetch a finished item with `studio_download` into a file path. Keep the artifact ID with the file.
- Video and other long generations can take tens of minutes. Ask the owner before starting one.
- `studio_list` shows existing items and `studio_retry` reruns a failed one. Rerun only when the
  requester asked for the output again.

## Presenting study outputs

Serve study outputs through the `artifacts` skill:

- Embed an audio or video file, or link a slide deck, in an HTML artifact. Keep the media unchanged.
- Upload a file as its own artifact page when it should stand alone.
- Publishing or sharing an artifact still needs the owner's approval through the `artifacts` workflow.
- If a studio file is missing or expired, report it as a retrieval limit. Do not rebuild the content.

## Confirm before changing or deleting

Ask the owner before these, unless the request already named the exact action:

- deleting a notebook, source, note or studio output (`notebook_delete`, `source_delete`,
  `studio_delete`);
- removing or changing sharing (`share_remove_user`, `share_set_access`, `share_set_user`);
- cancelling a research run (`research_cancel`);
- starting a video or other long generation.

Ask once with the exact target named, then carry out only what was approved.

## Verify and report

- NotebookLM answers and discovered sources are not authoritative. Check important or current claims
  against the original source and, where needed, outside evidence. Use the `research` skill for
  outside evidence.
- Keep quoted source text separate from generated interpretation in every finding.
- Report each finding with its notebook ID and source IDs.
- When a step fails, read its status first. Inspect with `notebook_list`, `source_list`,
  `studio_status` or `research_status` before retrying, and do not loop on a rate-limited generation.

## Authentication

Do not log in or repair authentication. If a tool reports an authentication failure, stop and
report it; the operator re-copies the login file.
Never print, log or store login material, cookies or tokens.
