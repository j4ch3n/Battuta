---
name: emil-design-eng
description: "Use when building or refining interactive UI components, micro-interactions, transitions, hover/press states, popovers, tooltips, drawers, or explanatory motion in HTML/CSS/JS so interactions feel responsive, physical, and polished."
---

# Design Engineering

## Objective and boundaries

Craft interactive UI details, motion timing, easing curves, and tactile
feedback so every invisible detail compounds into an interface that feels
responsive and natural.

Use this skill during frontend implementation and interaction refinement inside
commissioned work. It does not expand scope, add gratuitous decoration, or
override `prefers-reduced-motion` and accessibility requirements.

## Core philosophy

- **Unseen details compound:** when press states, easing, transform origins,
  and interruptible transitions work the way users subconsciously expect, the
  whole interface feels effortless.
- **Match motion to mood and frequency:** motion serves spatial consistency,
  state indication, explanation, feedback, or preventing jarring swaps—never
  filler.

## Animation decision framework

Before animating any element, answer these four questions in order:

### 1. Should this animate at all?

| Frequency | Decision |
| --- | --- |
| 100+ times/day (keyboard shortcuts, command toggles) | No animation. Ever. |
| Tens of times/day (hover effects, list navigation) | Remove or keep ultra-subtle |
| Occasional (modals, drawers, toasts, disclosures) | Standard snappy animation |
| Rare / first-time (onboarding, explanatory moments) | Can add authored delight |

Never animate keyboard-initiated repetitive actions; animation makes them feel
sluggish.

### 2. What is the purpose?

Valid purposes: spatial consistency (enter/exit from the same edge), state
indication, visual explanation, immediate tactile feedback, or preventing
jarring visual jumps. If the only reason is "it looks cool" on a frequent
interaction, skip it.

### 3. What easing should it use?

- **Entering or exiting:** `ease-out` (starts fast, feels responsive).
- **Moving or morphing on screen:** `ease-in-out` (natural acceleration and
  deceleration).
- **Hover or color change:** `ease`.
- **Constant motion (progress, marquee):** `linear`.

Prefer strong custom cubic-bezier curves over weak built-in CSS defaults:

```css
:root {
  /* Strong ease-out for UI interactions */
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  /* Strong ease-in-out for on-screen movement */
  --ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);
  /* Drawer / sheet curve */
  --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1);
}
```

Never use `ease-in` for UI entrances or dropdowns—delaying initial motion makes
the UI feel sluggish.

### 4. How fast should it be?

| Element | Duration |
| --- | --- |
| Button press feedback | 100-160ms |
| Tooltips, small popovers | 125-200ms |
| Dropdowns, selects, tabs | 150-250ms |
| Modals, drawers, sheets | 200-500ms |
| Explanatory / storytelling sequences | Longer only when pacing earns it |

Keep standard UI transitions under 300ms (with modals, drawers, sheets, and
toasts as documented exceptions). Make exits slightly faster than entrances
(for example, enter 220ms, exit 160ms).

## Component craft principles

### Buttons must feel responsive

Add subtle press feedback (`scale(0.97)`) on `:active` for pressable controls:

```css
.button {
  transition: transform 160ms var(--ease-out);
}
.button:active {
  transform: scale(0.97);
}
```

### Never animate from `scale(0)`

Nothing in the physical world appears from zero size. Start entrances from
`scale(0.95)` (or `>=0.9`) combined with `opacity: 0`.

### Make popovers origin-aware

Anchored popovers, menus, and tooltips should scale from their trigger via
`transform-origin`, not `center` (centered modals stay `transform-origin: center`).

### Tooltips: skip delay on subsequent hovers

Delay the first tooltip to prevent accidental flashes, then open adjacent
tooltips instantaneously while one is already active.

### Prefer CSS transitions over keyframes for interruptible UI

CSS transitions retarget smoothly when a user clicks or toggles rapidly;
`@keyframes` restart from zero. Use CSS transitions (or WAAPI / springs) for
state toggles, drawers, and toasts.

### Asymmetric timing and subtle blur crossfades

- Press/hold actions can be deliberate while release snaps back fast (e.g.,
  200ms `ease-out`).
- When a state swap looks jarring between two labels/icons, a subtle
  `filter: blur(2px)` + opacity transition blends the states smoothly (keep
  blur small; heavy blur is expensive).

### Animate entry states cleanly with `@starting-style`

Use `@starting-style` (with progressive fallback) to animate element entries in
pure CSS without JavaScript mount hacks:

```css
.panel {
  opacity: 1;
  transform: translateY(0);
  transition:
    opacity 220ms var(--ease-out),
    transform 220ms var(--ease-out);

  @starting-style {
    opacity: 0;
    transform: translateY(8px);
  }
}
```

### CSS transforms and `clip-path`

- Use percentage `translateY(100%)` / `translateX()` so off-screen slides adapt
  to the element's own dimensions without hardcoded pixel guesses.
- Use `clip-path: inset(...)` for crisp tab-indicator color transitions,
  comparison sliders, and clean directional reveals without extra layout cost.
- Keep group entrance staggers short (30-80ms, non-uniform, one entrance per
  container) and never block interaction while a stagger plays.

## Performance and accessibility

- **Animate compositor properties (`transform`, `opacity`, `clip-path`):** avoid
  animating `width`, `height`, `top`, `left`, `margin`, or `padding`.
- **Specify exact properties in `transition`:** never use `transition: all`.
- **Avoid updating inherited CSS variables every frame on large containers:**
  apply `element.style.transform` directly on the moving element during drag or
  pointer tracking.
- **Gate hover animations for pointer devices:**

```css
@media (hover: hover) and (pointer: fine) {
  .card:hover {
    transform: translateY(-2px);
  }
}
```

- **Respect `prefers-reduced-motion`:** remove movement/position animations and
  retain only brief opacity/color cues that preserve comprehension.

## Quick review checklist

| Avoid | Prefer | Why |
| --- | --- | --- |
| `transition: all 300ms` | `transition: transform 200ms var(--ease-out)` | Exact properties prevent layout thrash |
| `transform: scale(0)` | `transform: scale(0.95); opacity: 0` | Natural physical entrance |
| `ease-in` on dropdown/popover | Custom `var(--ease-out)` | Immediate visual response |
| No `:active` press state | `transform: scale(0.97)` on `:active` | Tactile confirmation |
| `transform-origin: center` on popover | Trigger-anchored `transform-origin` | Spatial continuity (modals stay centered) |
| Hover motion on touch screens | `@media (hover: hover) and (pointer: fine)` | Prevents sticky hover on tap |
| Keyframes on rapid toggles | CSS transitions or WAAPI | Smooth mid-flight interruption |
| Unbounded UI duration (>300ms) | 125-250ms (modals/drawers <=500ms) | Keeps interface feeling fast |
