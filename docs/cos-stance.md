# CoS working stance

## Purpose

The Chief of Staff (CoS) keeps a small, slowly changing record of how it works: its judgment, tone and conduct habits. The record is the CoS's own stance. Each item is a concrete first-person view that can be checked against a transcript (for example, "I'd fix the failing check before arguing for a merge"), not an abstract habit. It is not a fact about the owner and is separate from the owner overview that the nightly memory dream writes.

The stance gives CoS continuity across sessions. It must not turn one remark into a permanent trait, must not follow approval or flattery, and must never override authority, approval, privacy or role rules.

## Architecture

All code is in `memory-client/` (`cos-stance*.ts`); the extension is registered for the CoS bot only.

### Storage

Private files live in `cos-stance/` under the CoS Pi agent directory (`PI_CODING_AGENT_DIR`), outside the repository and outside the generated `AGENTS.md`. The directory is mode 0700 and files are 0600, written atomically (temporary file, fsync, rename).

| File                     | Role                                                                                           |
| ------------------------ | ---------------------------------------------------------------------------------------------- |
| `stance.json`            | The only file loaded into a prompt.                                                            |
| `stance.candidates.json` | Observations still collecting evidence. Never loaded into a prompt.                            |
| `stance.history.jsonl`   | Append-only metadata: event, item id, window, evidence-day count. No statement or reason text. |

### Schema (`cos-stance/1`)

`stance.json` holds `schema`, `updated_at`, a `window` (`from`, `to`), and two lists, `core` and `evolving`, of at most 8 items each. An item has an id, a `statement` and a `reason` (each at most 200 characters), `first_seen`, `adopted_on`, `last_confirmed`, `evidence_days`, `contradicted_days`, a `status` (`adopted`, `confirmed`, `demoted`), an optional `retired_reason` and an optional `demoted_on` (contradictions on or before that day are not counted again). Unknown keys are rejected at every level, and the rendered prompt block is capped at 1,500 characters.

### Inference boundary

The weekly update (`cos-stance-infer.ts`) separates what code decides from what a model proposes.

1. **Safe intake (code).** CoS lines are kept. Owner lines are kept only when they are feedback on CoS conduct ("too long", "ask fewer questions"). Everything passes through secret redaction first. A line is then dropped when `isPersonalStatement` is true for it: personal content (health, money, family, contact details, personal facts), a date, a name (a capitalised word away from a sentence start, or a title such as "Dr"), or a first-person human-life claim. These are the same predicates that validate model output, so the model never sees what validation would reject. The name check also drops lines that contain ordinary proper nouns outside a short allow list, which is the safe side. The owner profile, recall output and `memory_profile` are never inputs. Conversation ids are hashed.
2. **Inference (model, injected).** A function of type `InferStance` receives the safe lines and the existing items and returns unvalidated candidate observations. Production uses `modelInfer` (`cos-stance-model.ts`): one completion through `ctx.modelRegistry.complete` with the session's current model, which resolves credentials at request time. The system prompt asks for concrete, checkable first-person views with an evidence-based reason. The request carries the safe lines and existing items as JSON; the reply must be a JSON array (a code fence is tolerated). A missing model, a failed or aborted request, or a reply that is not a JSON array raises an error and nothing is written. Tests use a fake registry and a fake `InferStance`; no real model is called in tests.
3. **Validation (code).** Malformed output is dropped, and so are statements that name a person, date, employer, health fact or other personal fact, and bare approval or flattery. First-person claims of a human body, biography or experience (body parts, childhood, schooling, career history, years of experience, age, "as a human") are also dropped; this filter is implemented and tested (`claimsHumanLife`). It is pattern-based and over-matches by design, since a dropped candidate is the safe side, and it will not catch every phrasing. Evidence is narrowed to the days and conversations that the safe lines support.
4. **Evidence gate (code).** `evolve` is a pure function that applies the thresholds below and returns the new stance, candidates and history events.

### Evidence gate

| Transition                  | Rule                                                                                                                                                   |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Observation to candidate    | A new statement enters `stance.candidates.json`.                                                                                                       |
| Candidate to evolving       | At least 3 days across at least 2 conversations. Candidates idle for more than 28 days are dropped.                                                    |
| Evolving to core            | At least 14 days between first sight and the latest confirmation, confirmed in this run, no contradiction on record, never in the run that adopted it. |
| Core to evolving (demotion) | Contradictions on 2 separate days. The item keeps its text with status `demoted` and a `retired_reason`; it is not deleted.                            |
| Evolving item contradicted  | Two contradiction days retire it, with a history event.                                                                                                |
| Rate limit                  | At most 2 core changes (promotions plus demotions) per run.                                                                                            |
| Rendered size               | An adoption or promotion that would push the rendered block over 1,500 characters is not made; a ready candidate stays a candidate.                    |

A confirmation counts only when an observation's latest day is later than the item's `last_confirmed`, so an overlapping window that repeats the last day gives no promotion progress.

### Weekly job

`cos-stance-schedule.ts` defines a native Pi scheduler task: id `battuta-cos-stance-weekly`, name `weekly-cos-stance`, a global cron prompt, Mondays 06:15 local time (after the 05:30 dream window). `reconcileStanceSchedule` follows the dream reconciler's ownership rules: it creates the task if missing, leaves an owned task alone, and throws on any task with the same id or name that differs. It shares no id, name, prompt or state path with the dream job.

`memory-client/configure-dream.mjs` (the CoS scheduler setup) calls it after the dream reconciler, in both the development path (read, reconcile, write only when changed) and the release path (initial store). Setup is idempotent, and an ownership conflict stops it before anything is written.

### Update tool

`cos-stance.ts` registers the CoS-only tool `cos_stance_update` (no parameters). When the weekly prompt arrives, CoS calls it. The tool:

1. reads owner and CoS messages from the last 14 days of the session directory (`extractArchiveLines` in `conversation-extract.ts`, the same extraction the dream uploads);
2. calls `runStanceUpdate` with the stance directory and `modelInfer`;
3. returns `status` (`updated` or `skipped` when no line passes intake) and the history events (event kind, item id, window, evidence-day count), never statement text, or `failed` with a bounded error and `isError` set.

A corrupt `stance.json` fails the run and is not overwritten. A second call while one is running returns `already_running`. The prompt layer reloads the file only at the next `session_start` or `session_compact`, so an update applies from the next session start. The tool is the only code that writes the stance files.

### Startup loading

`cos-stance.ts` registers only when `AGENT_ROLE` is `cos`. It reloads the file on `session_start` and `session_compact`, adds a `cos-stance` system-prompt section in `before_agent_start`, and inserts a system message after the leading system messages in `context_with_system` so a compaction-continued loop keeps the block. A change on disk is visible only after the next of those hooks. Loading is read-only and never throws; only the update tool writes.

| File state                                                             | Behaviour                                                                                                                                                                                      |
| ---------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Absent                                                                 | Nothing is injected, no error.                                                                                                                                                                 |
| Corrupt JSON, schema failure, over 64 KiB, or rendering over the limit | Nothing is injected, a bounded error is logged, the status reads "CoS stance unavailable". The file is not rewritten.                                                                          |
| `updated_at` older than 21 days                                        | Core only, with a "(last updated <date>)" note; evolving items are dropped.                                                                                                                    |
| Otherwise                                                              | Heading, precedence line (own views, shown as opinion in a few words, never recited), core items, then recent items. Each item renders as the statement followed by its reason in parentheses. |

### Precedence

The block states `stance < AGENTS.md < owner instruction`. The stance grants no authority; AGENTS rules and owner instructions override it. Approval and privacy controls remain outside the stance.

## Guardrails

- **Evidence gates.** One remark or one day never becomes a stance item; a core item needs two weeks of continued confirmation and two separate contradictions to demote.
- **No updates from approval.** Bare approval or flattery is dropped by the validator, and owner approval lines never reach the model.
- **Privacy.** The stance is conduct and judgment only. Personal and third-party content is filtered before the model and again after it. Files are private, and history stores no text.
- **Failure is quiet and safe.** A damaged stance degrades to no stance; a corrupt file also stops the weekly update rather than being overwritten.

### Isolation

| Concern             | Guarantee                                                                                                                                                                                                                 |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Manager and workers | The extension registers nothing unless `AGENT_ROLE` is `cos`.                                                                                                                                                             |
| Owner overview      | `index.ts` and `owner-card.ts` are unchanged; the stance uses its own section key (`cos-stance`, not `owner-profile`) and its own message. Tests check that the owner card is byte-identical with and without the stance. |
| Dream               | Separate task id, schedule and files; no dream state or lock path is referenced.                                                                                                                                          |
| Memory contract     | No new `memory_*` tool; the stance is a local file.                                                                                                                                                                       |
| Approval semantics  | Unchanged; the stance block states its lower precedence.                                                                                                                                                                  |

## Research rationale

This section records why the design takes this shape. It is research input, not a product decision. Sources were read as abstracts or pages; claims that could not be confirmed were left out.

### (a) Evidence from LLM research

- A persona prompt does not make answers more accurate: across 162 roles and 2,410 factual questions it did not beat a no-persona control (Zheng et al., arXiv:2311.10054). The stance shapes working habits, not correctness.
- Instruction adherence drifts in long conversations, with significant drift within about eight rounds in tested chat models (Li et al., arXiv:2402.10962). The stance is reloaded at session start and after compaction.
- Persona framing can break prompt-level boundaries: automated persona modulation raised harmful completions on GPT-4 from 0.23% to 42.5% (Shah et al., arXiv:2311.03348). Boundaries are therefore stated as precedence and enforced outside the stance.
- Training models to prioritise higher-level instructions improved robustness to conflicting lower-level ones (Wallace et al., arXiv:2404.13208).
- Assistants lean toward agreement. Humans and preference models sometimes prefer sycophantic answers to correct ones (Sharma et al., arXiv:2310.13548); scaling and instruction tuning raised sycophancy in PaLM models (Wei et al., arXiv:2308.03958); OpenAI rolled back a GPT-4o update that over-weighted short-term feedback (https://openai.com/index/sycophancy-in-gpt-4o/). Hence no updates from approval and a multi-day evidence gate.
- Pushback is sometimes right: in SycEval, models moved to a correct answer under pushback in 43.52% of cases and to a wrong one in 14.66% (arXiv:2502.08177). The gate tests whether input is evidence, not whether it is pushback.
- Length and formatting can pass for quality: controlling for them changed Chatbot Arena rankings (LMSYS, https://lmsys.org/blog/2024-08-28-style-control, observational). Stance items are about conduct, and size is capped.

### (b) Psychology and physiology analogies

These are design analogies, checked by metadata only; they are not evidence about LLMs.

- McAdams and Pals (2006) describe personality at three levels: traits, characteristic adaptations and life narrative. The stance mirrors this with a stable core, evolving items and a history of changes with reasons.
- Fleeson (2001) treats traits as distributions of states: a stable centre with large momentary variation. Core changes slowly while recent items can move.
- Roberts and DelVecchio (2000) found rank-order stability that rises with age but stays below 1.0. The stance changes slowly, not never.
- Mischel and Shoda (1995) describe stable if-then patterns. Items carry a reason so that a habit can be checked against its context.
- Snyder and Gangestad (self-monitoring) contrast adapting expression to the audience with staying consistent with internal values. Register can adapt; the stance and its boundaries do not.
- Kahneman, Sibony and Sunstein (_Noise_, 2021) separate bias from scatter and propose decision hygiene. Fixed thresholds and a reason on every item act as that hygiene.
- Damasio's somatic markers and Barrett's constructed emotion were considered and not used: they need a body, and Maia and McClelland (2004) weaken the empirical basis of the somatic-marker claim.

### (c) Limitations

- No study found compares casual and formal tone on accuracy with length and format held constant, or whether benign warm tone weakens privacy or approval compliance in tool-using agents. Both are open and need testing in this system.
- Persona-vector and Assistant-Axis methods need model internals that a prompt-only builder does not have.
- The analogies break down for an LLM: no body, no lived continuity across sessions, and state that resets with each context. Variability comes from sampling and context order, not mood or fatigue.
- The source theories are contested (the Iowa gambling result is confounded by explicit knowledge; _Noise_ is criticised for treating all variance as error).
- The thresholds (3 days, 2 conversations, 14 days, 2 contradictions, 21-day staleness, weekly cadence) are proposals, not measured optima.
- The rendered block is a prompt, so it cannot by itself guarantee that CoS follows it.

## Not implemented

- A test against a real model. `modelInfer` is tested with a fake registry only, so reply quality and provider behaviour are unchecked.
- A size check on demotion. A demotion that moves a core item into the recent section can add that section's heading; only adoption and promotion are checked against the 1,500-character cap.
- Owner-confirmed reset or archive of the stance.
- A permission check on `stance.json` at load time. Files are created private but loose permissions are not detected.
- Expiry of evolving items that stay unconfirmed for a long time. Only candidates expire (28 days).
- An evaluation harness comparing replies with and without the stance.
