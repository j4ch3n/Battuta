# Task brief guide for commissions to `manager`

Use this guide when populating `objective`, `body`, and `requirements` in Agent
Mail to `manager`. Combine sections when a commission spans more than one task
type (for example, a research report delivered as an audience-facing artifact,
or a new feature with decided UI details).

Because `manager` cannot see the owner conversation, omit nothing the owner
explicitly decided—and never prescribe code structure, file edits, or worker
TODO breakdowns.

---

## Cross-cutting: Audience, presentation, and priority weights

Include an **Audience, presentation & weights** section in `body` whenever the
output will be read or used by people, or whenever the owner expressed which
quality dimension matters most.

- **Audience type & familiarity:** name who consumes the output—for example,
  owner-only working brief, executive/investor, technical peer, end-user, or
  public reader—and note what context they already know vs. do not want.
- **Presentation form & tone:** specify format (plain summary, comparison table,
  reading-first HTML explanation, slide deck, interactive UI, website),
  structure (decision-first vs. narrative walkthrough), target density/length,
  language, and tone.
- **What weighs more (priority ranking):** state the explicit tie-breaker when
  dimensions compete so Manager and Workers make aligned tradeoffs:
  - *Visual clarity and scannability > exhaustive detail*
  - *Verified primary numbers and source links > speed*
  - *Surgical diff and backward compatibility > architectural refactoring*
  - *Fast rough prototype to test an idea > visual polish*
  - *Mobile readability > desktop density*

---

## 1. UI / visual design

**Pass in `body`:**
- **Target surface & user goal:** which screen, view, or component changes and
  what the user needs to accomplish at a glance.
- **Layout & hierarchy:** regions, ordering, grouping, density, and target
  viewport (mobile, desktop, or both).
- **Visual rules & aesthetic:** theme/palette/tokens to match, explicit likes
  and dislikes (e.g., *"no full-card colored backgrounds"*, *"keep existing
  neutral chrome"*), typography/imagery rules, and any reference URLs or
  screenshots discussed with the owner.
- **States:** every decided state—default, empty/zero, loading, error, disabled,
  or overflow/truncation behavior.
- **Interactions & copy:** click/hover/expand/filter/copy behaviors, transitions
  the owner cared about, and exact labels, headings, or microcopy chosen.
- **Constraints & exclusions:** untouched areas, existing API/data contracts
  that must not change, and features explicitly deferred.

**Put in `requirements[]`:**
- Observable rendered regions, visual rules, and exact labels.
- Each decided state (including empty/zero/error) and user interaction.
- Explicit boundary checks (e.g., no backend changes or excluded controls).

**Leave in `Open for Manager`:** component decomposition, CSS/styling mechanics,
animation implementation, and test harness.

---

## 2. New function / feature

**Pass in `body`:**
- **User problem & end-to-end flow:** trigger, steps the user takes, and
  visible outcome.
- **Behavioral rules & edge cases:** inputs, outputs, permissions/roles,
  validation rules, failure handling, and every edge case settled with the owner.
- **Delivery mode & authority:** `routine` vs. `foundation` with reason (note
  that foundation work requires owner agreement on direction before starting and
  owner approval of the resulting revision before merge).
- **Constraints & exclusions:** backward compatibility, untouched interfaces,
  performance/privacy constraints, and capabilities explicitly deferred to later
  milestones.
- **References:** existing spec name/version (saved via `project-management` if
  extensive), Linear ticket, or prior decisions.

**Put in `requirements[]`:**
- Concrete user- or system-observable behaviors for the happy path and each
  decided edge case.
- Scope/compatibility boundaries that must hold.

**Leave in `Open for Manager`:** internal design (unless foundation direction
was agreed), module/file changes, assignment breakdown, and verification plan.

---

## 3. Bug fix / regression

**Pass in `body`:**
- **Observed vs. expected behavior:** concrete symptoms vs. what should happen.
- **Reproduction context:** exact steps, inputs, environment/branch/account/
  device, timestamps, verbatim error messages, screenshots, URLs, or logs shared
  by the owner.
- **Timeline & clues:** when it started, what recently changed, frequency, and
  user impact.
- **Authorization & fix boundary:** whether this is diagnosis-only (assessment)
  or authorized to fix and verify; surgical patch vs. acceptable behavior
  change; adjacent flows that must not regress.

**Put in `requirements[]`:**
- Root cause established with evidence (when not already known).
- The exact broken scenario produces the expected behavior.
- Adjacent behavior and existing checks remain unregressed.

**Leave in `Open for Manager`:** debugging path, file location of the fix, and
regression test structure.

---

## 4. Research report / comparison

**Pass in `body`:**
- **Decision to inform:** the concrete choice the owner or CoS will make from
  this report, and who holds the decision.
- **Questions & scope:** exact questions to answer, specific candidates/options
  to evaluate, and whether Manager should discover additional alternatives.
- **Evaluation criteria & priority weights:** explicit ranking of what weighs
  most, what is secondary, and what to ignore (e.g., *"maintenance burden and
  latency weigh most; ignore enterprise SSO pricing"*).
- **Audience & presentation:** who reads the report, expected format (concise
  decision brief, comparison matrix, reading-first HTML artifact, slide deck),
  depth, and tone.
- **Evidence boundary & freshness:** local codebase vs. live web vs. supplied
  URLs, recency/comparability bar, and hard dealbreakers.

**Put in `requirements[]`:**
- Each core question answered directly.
- Candidates compared against the stated weighted criteria.
- Clear recommendation with key tradeoffs, source links, and disclosed
  limitations/gaps.

**Leave in `Open for Manager`:** search queries, worker research split, and
synthesis mechanics.

---

## 5. Presentation / artifact / website

**Pass in `body`:**
- **Audience, presentation & weights:** audience type and assumed familiarity,
  required format (reading-first HTML report, slide deck, interactive visual,
  website, or memo), tone, length/density, language, and explicit priority
  weights (e.g., *"executive scannability and narrative clarity > raw data
  completeness"*).
- **Aesthetic direction & feel** *(use `design-principles` and `impeccable`)*:
  intended emotional feel, visitor mode (`Persuade`, `Operate`, `Read`, or
  `Experience`), chosen design language or visual muse (and whether to extend
  the default `theme.css` paint-chip baseline or establish a distinct visual
  world), what should lead the first viewport, and explicit visual dislikes
  (e.g., *"no purple gradients, glassmorphism, eyebrow tags, or equal 3-column
  icon cards"*).
- **Content boundaries:** core thesis and key takeaways decided with the owner,
  mandatory sections/figures/assets to include, and private or sensitive data to
  exclude.
- **Publish & sharing authority:** explicitly state `draft only` (opt-out: do not
  serve) or `publish approved`. A non-PDF, non-web-page artifact is served on the artifact host by
  default unless opted out with `draft only`; a served Markdown artifact also gets a rendered screenshot
  sent to the owner on Telegram as a standing review exception (not the source file or URL).
  `publish approved` is only for a web page after the owner's explicit serve/publish instruction, or
  where the owner explicitly approved that exact artifact; a PDF is never served but is delivered by
  Telegram file share. Name the state exactly: local draft created/staged; artifact-host
  served/published; Telegram file shared/attached; externally shared. A new web page is staged as an unpublished draft and the owner gets a
  screenshot of it through Telegram for review (not publish approval, not sharing the file or URL);
  serving needs the owner's later explicit serve/publish instruction. Also state whether Telegram attachment is
  explicitly requested, plus the intended external sharing scope.

**Put in `requirements[]`:**
- Deliverable matches the requested format, audience level, and stated priority
  weights.
- Visual execution honors the stated aesthetic direction, visitor mode, and
  visual dislikes.
- Required thesis, sections, and takeaways are covered without excluded content.
- Publish-authority boundary is respected and verified preview/URL check status
  is returned.

**Leave in `Open for Manager`:** UX flow and information-architecture
breakdown, component/state design, artifact vendor/library selection, CSS and
implementation mechanics, authoring workflow, and independent review
assignments.

---

## 6. Document extraction and device / external-account tasks

- **Layout-heavy documents (PDFs, scans, office files):** pass the exact file
  location, the specific questions to answer, the pages/sections/tables that
  matter, and whether key figures must be checked against source pages. Put
  source-page-backed answers in `requirements[]`.
- **Phone / external-account work:** pass the goal, permitted actions, target
  apps/accounts, explicit authority (especially whether posting, replying, or
  messaging is authorized vs. read/browse/screenshot only), and exact evidence
  needed (screenshots, captures, links). Put permitted actions and required
  evidence in `requirements[]`.
