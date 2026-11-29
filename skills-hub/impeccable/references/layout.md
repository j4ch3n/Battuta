# Layout

Layout turns product priority into reading order, grouping, rhythm, and usable
space. Diagnose the structural problem before moving elements around.

## Visitor mode

- **Persuade + Experience:** composition may be asymmetric, fluid, or
  intentionally bold when the chosen visual world earns it.
- **Operate + Read:** predictable structure, stable density, and navigable
  linearity are affordances that lower cognitive load.

Preserve the established visual world; layout changes structure inside it.

## Layout assessment

Inspect representative states and viewports (desktop and narrow mobile) with
rendered evidence:

- **Reading order (squint test):** with detail blurred, can you still identify
  the primary element, the secondary element, and major groups in order?
- **Grouping:** are related items close and distinct groups separated, or are
  boxes and borders compensating for weak proximity?
- **Rhythm:** do tight and generous intervals create deliberate cadence, or is
  one spacing value repeated until everything has equal weight?
- **Structure:** does the topology match the content and task? Are repeated
  cards, columns, or sections genuinely equivalent, or merely a template habit?
- **Density:** does the amount of information per region fit use frequency,
  decision complexity, and visitor mode?
- **Adaptation:** at narrow, intermediate, wide, and zoomed sizes, what
  reorders, collapses, wraps, or stays sticky? Do DOM and keyboard focus order
  still agree with visual order?
- **Extremes:** do long labels, empty states, overlays, sticky headers, and
  small touch targets expose structural breakage?

## Set the spatial thesis

Before building or restructuring, name:

- the primary reading or task path;
- what belongs together and what must separate;
- which element leads and which supports;
- the intended density and spacing rhythm;
- how structure adapts across viewports, input modes, and content extremes.

## Core spatial practices

- **Group by meaning.** Use proximity before adding boxes, cards, or dividers.
- **Create spacing contrast.** Pair tight intra-group spacing with generous
  inter-section separation using a consistent spacing scale (e.g. a 4-unit
  base).
- **Let hierarchy follow product priority**, not equal-column framework
  defaults.
- **Make responsive behavior structural:** reorder, collapse, reflow, or reveal
  based on what remains most important on smaller screens.
- **Use `gap` for sibling rhythm** rather than inconsistent child margins.
- **Keep touch targets comfortable** (at least 44x44px for interactive
  controls on touch screens) even when the visible icon or label is compact.
- **Use depth only to clarify state or hierarchy**, never as blanket decoration.
- **Repeat patterns for recognition; break repetition only when priority or
  content changes.**

## Verification checklist

Confirm against actual renders (never from markup alone):

- Squint test reveals primary, secondary, and major groups in order.
- Reading and task path stays clear on both desktop and phone widths.
- Related items group naturally; unrelated sections have breathing room.
- Density fits the visitor mode and task complexity.
- Long copy, empty states, and zoom do not break alignment or cause horizontal
  overflow.
- Visual order matches DOM and keyboard focus order.
