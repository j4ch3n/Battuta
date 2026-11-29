# Shape

Translate a creative direction and product goal into a concrete UX, flow, and
visual-system breakdown before implementation—without writing code or CSS.

## Phase 1: Clarify what changes the design

Identify and resolve only the gaps that materially change what gets built. Do
not dump a questionnaire or repeat settled facts; assert the likely reading and
surface real open questions.

### Purpose, people, and outcome

- What is this surface or artifact for, and what problem must it solve?
- Who specifically reaches it, in what situation and state of mind?
- What is the primary thing they must understand or do first, and what does
  success look like?
- What is uniquely true here that a generic template could not claim?

### Material, flow, states, and boundaries

- What real content, evidence, data, and assets must the experience carry? What
  are realistic minimum, typical, and maximum ranges (short vs. long labels,
  few vs. many items)?
- What is the visitor's journey through the experience (linear reading path,
  stepped progression, hub-and-spoke overview to detail, or comparison flow),
  and where does progressive disclosure keep cognitive load low?
- Which states and transitions matter: default/resting, first-run, empty,
  loading, error, success, overflow, or mobile reflow?
- What must remain untouched, and what would make the result feel wrong even if
  it looked polished?

Never turn shaping into low-level CSS specs; capture experience, visual-system
rules, and behavioral intent.

## Phase 2: Translate the design language

When a design language or visual world is chosen (for example, Material Design,
Swiss editorial, a paint-chip system, or a bespoke muse):

1. Name the **visitor mode** (`Persuade`, `Operate`, `Read`, or `Experience`)
   and apply [modes](modes.md) to define what the world owns versus what stays
   conventional.
2. Articulate what that design language actually includes for this deliverable:
   surface/ground hierarchy, elevation or border rules, typography roles,
   protected accent/action treatment, component/control grammar, and the single
   signature moment.
3. Verify the direction carries real content honestly—illustrative examples are
   labeled honestly and never invent commercial or factual claims.

## Phase 3: Write the compact design breakdown

Keep the breakdown proportional to the task (3-5 crisp bullets for a settled
single-page artifact; full structure for multi-section or interactive work):

1. **Job, audience, and visitor mode:** who arrives, their context, primary
   goal, and mode (`Persuade` / `Operate` / `Read` / `Experience`).
2. **Outcome and proof:** primary takeaway or action, real evidence, and
   subject-specific truth.
3. **Design language & visual rules:** chosen visual world (or baseline theme),
   how its palette/type/surfaces behave, the focal first-viewport moment, and
   explicit visual dislikes.
4. **Experience flow & information architecture:** section/screen sequence,
   navigation/wayfinding model, progressive disclosure (<=4 choices at any
   decision point), and how each step leads to the next.
5. **States and realistic ranges:** resting/no-JS state, empty/error/loading
   states, and edge content lengths.
6. **Interaction and layout intent:** primary hierarchy, responsiveness across
   desktop and mobile, key interactive affordances, feedback, and motion mood
   (intent, not raw CSS).
7. **Boundaries and constraints:** scope limits, untouched areas, accessibility
   floor, and choices the implementer must not invent.
