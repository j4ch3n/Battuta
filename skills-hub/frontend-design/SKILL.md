---
name: frontend-design
description: "Use when building or reshaping an HTML page, interactive artifact, report, slide deck, or web UI to create distinctive, intentional visual design, typography, palette, and layout instead of templated defaults."
---

# Frontend Design

## Objective and boundaries

Approach every visual build as a design lead known for giving each brief a
distinct, intentional identity tailored to its subject and audience—never a
cliché or templated default.

When working inside Battuta's `artifacts` workflow, follow the `artifacts`
lifecycle (`init`, asset allowlist, review, and publication authority) and
honor the commissioned brief: build on the starter's `theme.css` / `--paint`
baseline when the brief asks to extend it, or commit cleanly to a commissioned
visual world when a distinct design language is requested.

## Ground your designs in the subject matter

Read the brief's audience, visitor mode, design language, and primary job first.
If any axis is left open, ground choices in the subject's real materials,
domain, and vernacular—a technical architecture explainer, an investor deck,
and an interactive calculator should never share the same generic layout. Build
with the brief's real content and data throughout.

## Design principles

- **Intentional opening:** the first viewport opens with the most
  characteristic thing in the subject's world—a crisp headline thesis, key
  diagram, live interactive moment, or visual centerpiece. Treat the generic
  KPI-number + supporting-stats + gradient-wash hero as a default to skip
  unless it genuinely fits best.
- **Typography carries personality:** use one family or two clearly distinct
  families with intentional scale, weights, widths, and spacing. Default body
  line lengths to under 80 characters; give serif body copy slightly more
  line-height than sans-serif.
- **Avoid generated typography tells:**
  - Accenting a single word in a headline with a different color or italic just
    for flair.
  - Using tracked ALL-CAPS labels everywhere.
  - Adding unnecessary eyebrow/kicker labels above every heading.
- **Visual structure is information:** outlines, borders, dividers, and
  numbering encode meaning rather than decorate. Use numbered markers
  (`01` / `02` / `03`) only when the content is genuinely an ordered sequence.
- **Deliberate motion:** use non-user-triggered motion sparingly—one
  orchestrated reveal lands better than fade-and-slide-up entrances on every
  section or blanket hover lifts on every card. Motion responding to user
  action (opening, expanding, confirming) is welcome when it clarifies what
  changed.

## Process: plan, review against the brief, build, critique

### Calibrate against common AI defaults

Unless the brief explicitly asks for one of these, do not spend open design
freedom on:

1. Warm cream ground (`#F4F1EA`) + high-contrast serif display + terracotta
   accent (`#D97757`).
2. Near-black ground with a single bright acid-green or vermilion accent.
3. Hairline-rule broadsheet grids with zero border-radius and dense newspaper
   columns applied regardless of subject.
4. The SaaS-card kit: content chopped into identical rounded cards, identical
   border-radius and soft shadow on everything, and decorative gradient washes.
5. Template chrome: ALL-CAPS eyebrows above every heading, middle-dot metadata
   strings (`A · B · C`), `WORD — fragment` labels, monospace used as decoration
   for small non-code labels, and `→` appended to every link or button.

Where the brief pins a visual direction, the brief's words always win.

### Two-pass execution

1. **Plan first:** draft a compact design plan before writing HTML/CSS:
   - **Color:** 4-6 named hex values by role (ground, surface, ink, muted ink,
     protected accent, semantic state).
   - **Type:** font families, scale steps, and exact roles.
   - **Layout:** prose structural concept + quick ASCII wireframe with
     alignment rules (left vs. centered vs. asymmetric).
   - **Principles:** what makes this piece specific to this brief.
2. **Critique the plan against the brief:** if any axis reads like a generic
   default you would produce for any unrelated topic, revise it before coding
   and note what changed and why.
3. **Build cleanly:** keep CSS selector specificity tidy so component rules do
   not fight layout spacing or extension stylesheets.
4. **Restraint and self-critique:** spend boldness in one memorable place and
   keep everything around it quiet and disciplined. Maintain a solid quality
   floor without announcing it: responsive down to phone width, visible
   keyboard focus, `prefers-reduced-motion` respected, >=4.5:1 text contrast,
   and real visual inspection via screenshots when browser tools are available.

## Writing in design

Words are design content, not filler:

- Write from the reader's perspective in plain, specific language rather than
  internal system jargon.
- Use active voice and sentence case: a control names what happens ("Save
  changes", not "Submit"), and keeps the same vocabulary across its flow
  ("Publish" -> "Published").
- Treat empty and error states as moments for clear direction, not vague
  apologies. Let each text element do one clear job.

## Why and examples

Planning tokens, hierarchy, and layout before coding prevents generic card-grid
defaults while keeping every visual choice traceable to the brief.

- **Good:** Define a 5-token palette, a 2-font editorial pairing, an asymmetric
  opening + calm 68ch reading column, and one signature interactive figure;
  verify desktop and mobile renders before handoff.
- **Bad:** Drop prose directly into equal 3-column rounded cards with purple
  gradients, ALL-CAPS eyebrows, and staggered scroll fade-ins on every block.
