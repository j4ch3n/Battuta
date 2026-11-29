---
name: impeccable
description: "Use when shaping UX/UI direction, selecting a visitor mode (Persuade, Operate, Read, Experience), translating a chosen design language into experience flow, states, and layout structure, or critiquing and auditing rendered interfaces for hierarchy, cognitive load, usability heuristics, accessibility, and anti-slop craft."
---

# Impeccable

## Objective and boundaries

Bring design-director rigor to visual direction, UX shaping, spatial layout, and
critique so deliverables feel intentionally authored for their audience rather
than assembled from generic templates.

This skill supplies shared design vocabulary, visitor-mode rules, UX/flow
shaping, and structured critique rubrics. It does not grant execution,
publication, or browser/tool authority, and it does not prescribe CSS
implementation details when used only for briefing or review.

## Core principles

- **The brief wins.** Honor pinned aesthetics, design languages, eras,
  materials, typefaces, and palettes even when they conflict with a generic
  pattern warning. Redirecting a clear brief toward your own default habit is
  failure.
- **Refinement preserves; redesign replaces.** Refinement keeps the incumbent
  identity, behavior, copy, and everything outside scope. Redesign keeps product
  truth, content, and constraints, but treats the old look as anti-reference
  and commits to one replacement visual world rather than half-polishing the
  discarded look.
- **Scale ambition to the surface's visitor mode.** On `Persuade` and
  `Experience` surfaces, commit boldly to a distinctive point of view. On
  `Operate` and `Read` surfaces, ambition shows as precision, wayfinding, and
  restraint, while patterns the visitor already knows earn their place.
- **Keep loaded symbols out of decoration.** Never use emblems tied to
  militarism, supremacy, or hate movements as motifs or ornament (factual
  documentation of a symbol stays factual).
- **Verify against real renders.** Judge layouts, hierarchy, contrast, and
  interactions from actual desktop and narrow-viewport renders rather than
  intent or markup alone.

## Visitor modes

Choose the mode from the **surface**, not the company or product (a tool's
launch page is `Persuade`; a design studio's documentation is `Read`):

- **Persuade:** the visitor decides and acts (landing pages, pitches,
  campaigns, comparisons meant to drive a decision). Design earns attention and
  makes the primary action unmistakable.
- **Operate:** the visitor completes a task (app UI, dashboards, tools,
  settings, interactive calculators). Scanability, clear states, and familiar
  controls outrank expression; brand lives in palette, type, density, and one
  signature move.
- **Read:** the visitor understands something (reports, explainers, articles,
  documentation, slide narratives). Reading order, comprehension, and
  wayfinding lead; the visual world owns the frame while the reading column
  stays calm.
- **Experience:** the visitor is inside the work itself (showcases, portfolios,
  galleries, visual stories). Let the artifact lead from the first viewport so
  chrome recedes.

Read [modes](references/modes.md) when translating a chosen design language into
what the visual world should own versus leave conventional for that mode.

## Workflow and references

Load only the reference needed for the current stage:

1. **Choose mode & world boundaries:** read [modes](references/modes.md) to
   decide how strongly the chosen design language shapes structure, frame,
   navigation, and signature moments.
2. **Shape experience, flow & states (before build):** read
   [shape](references/shape.md) to turn a creative direction into a concrete UX
   and experience breakdown—job, audience, visitor mode, sequence/flow, content
   ranges, interaction states (default, empty, loading, error, overflow), and
   boundaries—without writing CSS.
3. **Structure spatial layout & hierarchy:** read [layout](references/layout.md)
   to define reading order, grouping by proximity, spacing rhythm, density, and
   responsive adaptation.
4. **Enforce the mechanical quality floor:** read
   [craft floor](references/craft-floor.md) for contrast, spacing, type scale,
   browser-surface polish, and concrete category defaults to refuse.
5. **Critique a built surface:** read
   [critique rubric](references/critique-rubric.md) to evaluate design
   specificity, cognitive load (Working Memory Rule <=4 items), Nielsen's 10
   Usability Heuristics, persona walkthroughs, and P0-P3 severity findings.

## Why and examples

A shared vocabulary between creative direction, UX/flow planning, and critique
prevents aesthetic intent from evaporating between handoffs.

- **Good (UX breakdown for a Read/Operate explainer):** *"Visitor mode: Read.
  Design language: Material-inspired light surface with crisp elevation only on
  interactive controls. Flow: lead with the 1-sentence conclusion and key metric
  bar, followed by a 3-step interactive comparison (<=4 visible controls at once),
  then supporting evidence table. States: resting summary readable without JS,
  empty-filter message with reset action, mobile single-column stack with sticky
  section jump. Refuse: identical 3-up icon cards, eyebrow tags, gradient text."*
- **Bad (vague direction):** *"Make a clean dashboard with nice Material styling
  and good UX."* **Why it fails:** leaves visitor mode, information hierarchy,
  user flow, edge states, and anti-slop boundaries unspecified, so execution
  defaults to generic cards and cluttered controls.
