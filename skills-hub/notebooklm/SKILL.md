---
name: notebooklm
description: Use when researching or studying with NotebookLM sources, collecting evidence and notes in a notebook, or producing source-grounded slides, audio, video or other study outputs.
---

# NotebookLM

NotebookLM keeps the sources for a topic in one notebook and answers from them, with citations, so
understanding builds across sessions instead of starting over. It can also turn those sources into
study outputs. Use the `notebooklm` MCP tools. Read each tool's schema for its parameters.
Keep every notebook, source, research run and studio output ID from the results, and pass
explicit IDs on each call.

Prefer this workflow when it fits the question, access and evidence boundary. A direct
lookup may be better for a quick fact; use other tools when appropriate or when
NotebookLM is unavailable. Respect role delegation and privacy. Use the `research`
skill to select and evaluate evidence, including when to use originals or curated
packets. Never upload local-only or unauthorized material.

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

For permitted curated notes, `source_add` supports `source_type: "text"` with `text`
and an optional `title`; this makes the packet a source. `note_save` creates a
separate note with `notebook`, `title` and `content`; do not assume a note is a
source. File uploads over the HTTP connector may require the returned upload
instructions; a local path is not automatically accessible to the server. Inspect
the schema and upload result. Keep source attribution and use `source_wait`.

Check imported web pages for missing images, embedded content or thin text. Add
permitted relevant material separately when needed. Ask focused questions about
comparisons, disagreements and what evidence could change a conclusion; ask for
citations and inspect consequential passages in the originals.

## Curate a useful notebook

- Organize a notebook around a question or connected project, not a file type.
  Start with relevant sources and add material that fills a gap or tests an
  alternative; a larger collection is not necessarily better evidence.
- Use authorized originals when their context matters. For scattered excerpts,
  make a focused text source with the author, title, date, original location and
  page or section beside each quote. Label your interpretation separately. Use
  both originals and packets when useful; a packet is not a substitute for
  checking the original.
- Inspect what was imported: web pages omit embedded media, YouTube imports use
  transcripts, and Google files omit comments and footnotes. If a missing figure,
  table or passage matters, inspect the original and add authorized context.
- Inventory which sources address the question before synthesizing. Ask one
  focused question at a time: extract claims and limitations, compare agreement
  and disagreement, then ask what the sources cannot answer or what would change
  the conclusion. Name or select relevant sources to narrow the question.
- Trace important citations to their passages and check context, dates, units and
  scope. Keep an attributed note of verified findings and open questions; a saved
  note is not automatically an uploaded source.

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
- For asynchronous generations, poll `studio_status` until the item is `completed`. Proceed only
  on `completed`; `failed` and `removed` items are not usable. A `not_found` result may be a
  short listing delay. Mind maps return synchronously with a map ID and tree instead of a task ID.
- Fetch a finished item with `studio_download` into a file path. Keep the artifact ID with the file.
- Video and other long generations can take tens of minutes. Ask the owner before starting one.
- `studio_list` shows existing items and `studio_retry` reruns a failed one. Rerun only when the
  requester asked for the output again.

### Choose and review the format

Honor a requested format. Otherwise choose for the audience: slides support a
structured visual presentation; audio suits listening and conversational exploration;
video suits a visual narrative where imagery or motion helps. These are strengths,
not guarantees. Check the tool schema for available options and source selection.

- **Slides:** provide a concise audience, purpose and narrative brief and select
  relevant sources. Inspect each slide for readable evidence, visual errors and
  supported claims. Substantive revisions may not consult sources: verify them
  against the originals.
- **Audio:** specify audience, listening context, central questions and depth.
  Listen for mispronunciations, overstatements and lost caveats; provide source
  references separately when listeners need to check a claim.
- **Video:** specify audience, sequence and concepts that benefit from visuals.
  Watch for misleading imagery, narration that disagrees with sources and
  unreadable text. Attractive visuals are not evidence.
- **Infographics:** use for a compact visual summary. Specify the audience,
  key relationships and desired orientation; check labels, numbers and visual
  comparisons against the sources.
- **Reports:** use for a structured briefing, study guide or other written
  synthesis. Specify the question and intended reader; check citations, omissions
  and whether conclusions exceed the evidence.
- **Data tables:** use to extract comparable facts across sources. Specify rows,
  columns, units and missing-value treatment; verify every consequential cell and
  do not force incompatible measures into a comparison.
- **Mind maps:** use to explore concepts and relationships, not to prove them.
  Check links and hierarchy against the sources and flag speculative connections.
- **Quizzes and flashcards:** use for recall and practice. Specify audience,
  difficulty and concepts; check answers, ambiguous questions and explanations
  against the sources.

Record the source set and generation time. Existing outputs do not automatically
refresh when sources change; regenerate when appropriate and authorized. Inspect
the actual output and verify important claims before delivery. Report review gaps.

## Presenting study outputs

Serve study outputs through the `artifacts` skill:

- Embed an audio or video file, or link a slide deck, in an HTML artifact. Keep the media unchanged.
- A deck file is not a standalone artifact entry. Link it from an HTML artifact,
  include the file explicitly with `build --file relative/path`, and check its
  type, size and intended sharing scope. Public assets have a 25 MiB limit.
- Review the deck or media itself; a screenshot of its HTML wrapper is not
  evidence that the output was reviewed.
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
