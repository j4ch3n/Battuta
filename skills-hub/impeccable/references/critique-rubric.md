# Critique Rubric

Structured evaluation rubric for judging both aesthetic specificity and user
experience/flow against actual renders and interactions.

## Design specificity check (run first)

Before scoring individual heuristics, answer: **does this surface feel authored
for this specific subject and brief, or could an unrelated topic wear the same
layout unchanged?** Name concrete strengths, category-interchangeable defaults,
and whether the chosen design language and visitor mode held all the way through
to execution.

## Cognitive load assessment

Cognitive load is the total mental effort required to read or operate a surface:

- **Intrinsic load (the task itself):** structure into discrete steps,
  defaults, and progressive disclosure.
- **Extraneous load (bad design):** eliminate ruthlessly—confusing navigation,
  unclear labels, visual noise, inconsistent controls, unnecessary steps.
- **Germane load (building understanding):** support with clear patterns,
  timely feedback, and gradual reveal of complexity.

### Cognitive load checklist

Evaluate against these 8 checks (0-1 failures = low load; 2-3 = moderate; 4+ =
high load, fix required):

- [ ] **Single focus:** primary takeaway or task stands out without competing
      chrome.
- [ ] **Chunking:** related information is grouped cleanly (<=4 items per
      group).
- [ ] **Grouping:** related items sit close together by proximity before adding
      borders or cards.
- [ ] **Visual hierarchy:** what matters most is obvious at a glance.
- [ ] **One thing at a time:** users make one clear decision before moving to
      the next.
- [ ] **Minimal choices (Working Memory Rule):** <=4 visible options/controls
      at any decision point (5-7 pushes limits; 8+ causes overload).
- [ ] **Working memory:** users do not need to memorize details from an earlier
      section to act on the current one.
- [ ] **Progressive disclosure:** secondary detail appears when needed rather
      than crowding the first view.

### Common cognitive-load violations

1. **Wall of options:** 10+ ungrouped choices -> group, highlight default, use
   progressive disclosure.
2. **Memory bridge:** requiring recall across sections -> co-locate needed
   context.
3. **Hidden navigation:** no clear sense of position -> show active state,
   contents, or progress.
4. **Jargon barrier:** unexplained technical labels -> plain language or inline
   definitions.
5. **Visual noise floor:** equal visual weight everywhere -> establish one
   primary, 2-3 secondary, mute the rest.
6. **Inconsistent patterns:** similar actions look or behave differently ->
   standardize interaction grammar.
7. **Multi-task demand:** forcing reading + deciding + navigating at once ->
   sequence the flow.
8. **Context switch:** bouncing across panels/modals for one decision -> keep
   decision inputs together.

## Nielsen's 10 Usability Heuristics (0-4 scale)

Score honestly (0 = broken, 1 = poor, 2 = mixed, 3 = good, 4 = genuinely
excellent). Mark heuristics that genuinely do not apply to the surface mode
(commonly #7 and #10 on `Persuade` or `Experience` surfaces) as `n/a` and score
against the applicable maximum:

1. **Visibility of system status:** clear feedback, loading, active states,
   progress, and current location.
2. **Match between system and real world:** audience vocabulary, natural
   reading/task order, recognizable conventions.
3. **User control and freedom:** easy reset, cancel, back, escape, and undo
   paths.
4. **Consistency and standards:** consistent terminology, visual tokens, and
   interaction behavior throughout.
5. **Error prevention:** clear constraints, safe defaults, and unambiguous
   labels.
6. **Recognition rather than recall:** visible options, labeled icons,
   contextual cues rather than hidden gestures.
7. **Flexibility and efficiency of use:** keyboard navigation and fast paths
   without cluttering basic use.
8. **Aesthetic and minimalist design:** every visible element earns its space
   and serves hierarchy.
9. **Error diagnosis and recovery:** plain-language errors with concrete
   recovery steps near the source.
10. **Help and documentation:** concise, task-focused inline guidance when
    needed.

### Health bands (percentage of applicable maximum)

- **90%+** (36-40 / 40): Excellent — minor polish only.
- **70-89%** (28-35 / 40): Good — solid foundation, address weak spots.
- **50-69%** (20-27 / 40): Acceptable — meaningful UX/visual improvements
  needed.
- **30-49%** (12-19 / 40): Poor — structural UX or visual overhaul needed.
- **<30%** (0-11 / 40): Critical — unusable or broken core experience.

## Persona walkthroughs

Select 2-3 personas matching the surface type and walk the primary flow as each,
reporting specific broken elements rather than generic observations:

- **Alex (Impatient Power User):** skips intros, uses keyboard navigation,
  abandons slow unskippable animations or bloated step counts.
- **Jordan (Confused First-Timer):** needs the main takeaway or action obvious
  within 5 seconds, labeled icons, plain wording, and clear next steps.
- **Sam (Accessibility-Dependent User):** tabs linearly, relies on headings,
  ARIA labels, visible focus rings, >=4.5:1 contrast, non-color state cues, and
  200% zoom.
- **Riley (Deliberate Stress Tester):** probes empty states, very long strings,
  narrow viewports, back/refresh mid-flow, and missing-data edge cases.
- **Casey (Distracted Mobile User):** phone-width viewport, one-handed thumb
  reach, >=44px tap targets, scannable chunks, resilient to interruption.

| Surface type | Recommended personas |
| --- | --- |
| Report / explainer / docs (`Read`) | Jordan, Sam, Casey |
| Landing / pitch / comparison (`Persuade`) | Jordan, Riley, Casey |
| Interactive tool / dashboard (`Operate`) | Alex, Sam, Riley |
| Showcase / gallery (`Experience`) | Jordan, Casey, Sam |

## Issue severity (P0-P3)

- **P0 (Blocking):** prevents reading or completing the primary task, breaks
  layout, or violates commissioned boundaries.
- **P1 (Major):** causes real confusion, high cognitive load, contrast/a11y
  failure, or clear departure from the commissioned design language/feel.
- **P2 (Minor):** noticeable craft or flow roughness with a straightforward fix.
- **P3 (Polish):** optional refinement worth doing if time allows.

Each finding names: **severity, exact location, observed defect, reader/user
impact, and concrete fix.**
