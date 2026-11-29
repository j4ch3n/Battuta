# Craft Floor

The baseline quality floor and category defaults to refuse. A pinned brief or
committed visual world overrides guidelines here except explicit accessibility
and clarity bans; default habit never overrides them.

## Mechanical checks (verify on actual renders)

- **Contrast:** body and placeholder text >=4.5:1, large text >=3:1. On colored
  surfaces, tint secondary text from that hue or foreground rather than flat
  gray.
- **Depth:** shadows carry a directional offset and soft blur. Avoid zero-offset
  colored glow halos as decoration.
- **Spacing:** tight intra-group spacing, generous section separation, and more
  space above a heading than below it.
- **Type:** comfortable body measure (60-75ch), disciplined display scale (avoid
  uncontrolled oversized headers), tight display tracking stopping at `-0.04em`
  (`-0.02em` to `-0.03em` usually reads cleaner), balanced headings, obvious
  scale/weight steps, and zero text overflow at narrow viewports.
- **Motion:** one authored moment rather than scattered effects or identical
  fade-up entrances on every section. Prefer smooth `ease-out` from an
  already-visible resting state, and respect `prefers-reduced-motion`.
- **States:** real content plus hover, active, disabled, loading, error, and
  empty states, working interactive controls, responsive composition, and
  visible keyboard focus.
- **Browser surfaces:** theme the parts browsers style by default—text
  selection, focus rings, underline offset, scrollbars where appropriate, and
  tabular numerals (`font-variant-numeric: tabular-nums`) in tables and metrics.
- **Copy:** use the subject's own plain language. Controls name their action;
  errors name the problem and the recovery.
- **Coverage:** every brief requirement is present and findable within seconds.

## Category defaults to refuse

Unless the brief explicitly calls for one of these, replace it with an
intentional design choice:

### Page scaffolds

- Identical equal-size cards of icon + heading + paragraph as the main page
  structure (and never nest cards inside cards).
- The generic hero-metric template (oversized KPI + small label + supporting
  stat chips + gradient wash) when another opening fits the subject better.
- Tracked uppercase eyebrow/kicker labels repeated above every section heading—
  let the heading carry its own weight.
- Numbered section markers (`01` / `02` / `03`) when the content is not a real
  ordered sequence or timeline.
- Modals for tasks that do not require interruption or protected focus.

### Surface habits

- Gradient text (use scale, weight, or color contrast for emphasis).
- Glassmorphism and backdrop blur used as generic decoration rather than a
  functional overlay.
- Colored left-border accent rails on cards or callouts; use a clean border,
  surface tint, or clear typographic hierarchy instead.
- Hard zero-blur offset shadows (`box-shadow: 4px 4px 0`) outside an explicitly
  neobrutalist visual world.
- Double-declared elevation (a 1px border plus a wide soft shadow on the same
  card—pick one) or uniform medium border-radius everywhere regardless of role.
- Decorative sparklines, fake progress rings, or placeholder tiles standing in
  for real evidence.
- Monospace used as "technical" costume rather than for code, data, or
  measurements.
- Raw Unicode emoji standing in for an icon system; use clean consistent SVG
  icons or omit icons.
- Amateur sketchy/doodle SVG scenes imitating illustrations; use crisp geometry,
  real diagrams, or intentional imagery.
- Unmotivated striped or grid CSS background overlays without a real blueprint,
  chart, or canvas beneath them.
- Light or dark theme chosen by category habit instead of reading context and
  brief intent.

The craft floor holds execution quality steady; it never replaces the committed
visual direction.
