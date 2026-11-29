---
name: design-principles
description: "Use when establishing creative direction, choosing a visual design language or emotional feel for a presentation, website, UI, or artifact, diagnosing why a design feels generic or off, or setting taste boundaries and anti-slop rules."
---

# Design Principles

## Objective and boundaries

Establish intentional visual taste and creative direction before execution begins:
what the audience should feel, what design language or visual muse grounds that
feeling, what hierarchy carries the message, and what generic defaults to refuse.

This skill guides creative direction, visual critique, and taste coaching—not
code or CSS implementation. Loading it does not grant publication, tool, or
execution authority.

## Core principles

### Design serves the message

A designer's job is to take what is being said—the positioning, the copy, the
emotional intent—and give it proper emphasis, clarity, and delight. Design is
not decoration applied on top of meaning; it is the arrangement of meaning so a
person feels the right thing in the right order.

Copy and intent come before visual direction, and direction comes before build.
If you cannot explain why an element belongs on the page or deck, it should not
be there.

### Defaults, not laws

Every rule here is a default with intent behind it, not a law. You can override
any default—provided you can state why. If you cannot articulate what breaking a
rule buys for this brief, the default stands.

### Designed vs. assembled

Most work sorts into one of two buckets:

- **Assembled:** elements placed wherever there was a gap, sized by default
  rather than importance. Everything carries the same weight and the template
  shows through.
- **Designed:** every element is ranked, then given scale, position, and space
  matching its rank. You can name the single most important thing in any view
  before reading a word.

Test: name the one thing that matters most here. Does its size, position, and
surrounding space match that rank?

### Hierarchy is the job

Hierarchy tells the viewer where to look first, what supports it, and what is
connected.

- Maintain unmistakable distinction between primary, secondary, and tertiary
  elements in scale, color, and space.
- Repeat treatments to signal same-kind structure; break the pattern only to
  signal a meaningful shift.
- Most weak design is not ugly—it is flat, with everything shouting at once.

### Restraint is a feature

The reflex of generic generation is to add more color, weight, borders, cards,
and motion. Protect what carries the message by removing what competes with it:

- **Protect the accent/action treatment.** Minimize it everywhere else so it
  means something when it appears.
- **Bold is a tool, not a starting point.** Keep body copy at natural reading
  weight; reserve heavy weight for what earns it.
- **Keep palettes disciplined.** A tight role-based palette (ground, ink,
  surface, one committed accent, semantic states) beats sprawling color ramps.
- **Consolidate.** Three substantial sections beat five thin ones.

Restraint is not minimalism-as-style: a bold or playful direction still has
discipline when every loud choice is intentional.

### Contrast, not competition

When pairing two typefaces, colors, or structures, make them contrast (clear
leading and supporting roles) rather than compete (nearly identical, creating
tension without payoff). When a monospace register is needed for code or
measurements, choose a cohesive companion rather than stapling one on as
"technical" costume.

### Emotion before execution

Before choosing a visual language, ask: **what should the audience feel?**
Execution is downstream of emotion. Anchor the feel using concrete **muses** or
established **design languages** (for example, Material Design, Swiss editorial
typography, a physical field guide, a MINI paint-chip palette, or a crisp
financial broadsheet) rather than vague adjectives:

- **Visual relevance is mandatory:** pick references with concrete visual DNA
  (palette, surface material, type voice, spacing rhythm, signature move).
- **Specificity over everything:** "clean and modern" is the absence of a
  direction; "quiet technical precision with generous white space and one
  high-contrast signal color" is a direction a team can execute.
- **Abstract the muse:** distill geometry, color story, and rhythm from the
  reference instead of wearing it as literal costume.

### Coherence is the floor; distinctiveness is the bar

Hold any visual direction to two separate questions:

1. **Is it coherent?** Does it hold together around one point of view?
2. **Is it distinct?** Without the title or logo, could this belong only to this
   subject, or is it the category's default template?

Also separate **distinctiveness** from **execution craft**: clean-looking pages
often hide real execution flaws (weak type scale, inconsistent spacing, generic
card grids), while familiar conventions can still be executed with high craft
when the brief calls for familiarity. Consult [AI slop tells](references/ai-slop.md)
to name concrete generated-design tropes to refuse.

### Distinctiveness must survive application

A compelling direction on paper fails if the built artifact quietly reverts to a
generic centered column of equal cards. Name explicit visual dislikes and
anti-goals up front so the visual thesis survives into execution.

## Workflow for setting creative direction

1. **Name the job and audience:** who is reading or using this, in what context,
   and what must they understand or do first?
2. **Set the emotional target and visual world:** name the intended feel and pick
   one concrete design language or muse (and note whether to extend an existing
   baseline theme or establish a distinct visual world).
3. **Define hierarchy and restraint:** state what leads the first viewport, how
   boldness is spent in one memorable place, and what stays quiet.
4. **Name explicit visual dislikes:** consult [AI slop tells](references/ai-slop.md)
   and list concrete tropes to avoid for this brief.
5. **Hand off intent, not CSS:** express direction in terms of feel, design
   language, hierarchy, and anti-goals so downstream UX breakdown and engineering
   have clear taste boundaries without micromanaging implementation mechanics.

## Coaching someone else's design

- Offer specific direction rather than vague adjectives ("warmer paper tone with
  tighter editorial rhythm" instead of "make it pop").
- Judge the actual artifact against both the message and the intended feel.
- Treat owner visual corrections as durable preferences for the current scope.

## Why and examples

Concrete creative direction gives downstream UX planning and engineering a real
visual target instead of forcing them to fall back on generic AI defaults.

- **Good direction:** *"Mode: Read. Feel: crisp Swiss editorial report—white
  paper ground, high-contrast black typography, generous margins, one muted
  cobalt signal color for key metrics. Lead the first viewport with the headline
  finding and comparison chart. Avoid: dark-mode neon, purple gradients,
  3-column icon-card grids, and uppercase eyebrow tags above headings."*
- **Bad direction:** *"Make it look modern, clean, and visually appealing with
  nice cards and smooth animations."* **Why it fails:** gives no design language,
  emotional target, hierarchy, or dislikes, so execution collapses into generic
  template defaults.
