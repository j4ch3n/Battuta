# Solo founder playbook index

This index is the single source for which raw data files exist and how to use them. For any business topic, check both success patterns (`patterns.json`, `insights.md`) and failure modes (`failure-modes.md`). The success files show what founders did; the failure file shows how ventures stalled, ran out of money, or burned out. An answer from only one side is skewed. Never invent counts or patterns; if the data does not cover the question, say so.

## Raw files (in this skill's `references/`)

| File | Size | What it holds | Read it when |
|---|---|---|---|
| `references/patterns.json` | 46,713 bytes | Structured success and failure patterns. 11 top-level categories: Idea Generation, Validation, Building/Development, Launch, Marketing/Distribution, Growth, Monetization, Challenges/Failures, Team/Hiring, Cost/Expenses, Advice/Lessons. Each holds `patterns` (name, description, count, example video IDs) and keywords. | You need exact counts, pattern names, or a keyword/tool lookup. |
| `references/insights.md` | 29,573 bytes | Readable descriptions of the same patterns, grouped by category, with keywords and tools. | You want the wording and context behind a pattern. |
| `references/failure-modes.md` | 9,081 bytes | Failure taxonomy: 7 primary failure modes ranked by frequency, 7 cross-cutting anti-patterns, with kill mechanisms and countermeasures. | The topic touches risk, runway, burnout, building without validation, pivots, or any "why might this fail" question. |

## Which file for which question

- Exact counts, pattern names, category browsing, or keyword/tool lookup: `patterns.json`.
- Wording and context behind a success pattern, or how founders did something: `insights.md`.
- Risk, runway, burnout, building without validation, pivots, post-mortems, "why might this fail": `failure-modes.md`, plus the Challenges/Failures, Validation, and Cost/Expenses categories in `patterns.json`.
- Any other business question (idea, growth, pricing, launch, plan): one success file and `failure-modes.md`, matching the relevant categories.

## Detailed skills

Load one when the conversation needs deeper focus than a quick check.

- `solo-analyze`: evaluate a business idea. Classify its origin, weigh strengths and risks, and suggest a validation path.
- `solo-failures`: diagnose, post-mortem, or pre-mortem a venture against the failure modes, ranked by frequency, with the kill mechanism and one next move.
- `solo-growth`: choose growth and distribution channels, organic versus paid, and monetization for an existing or early business.
- `solo-patterns`: look up or browse patterns by category or keyword, with counts.
- `solo-playbook`: turn a stated goal ("how do I...") into grounded steps, tools, and realistic timelines.
- `solo-roast`: give a direct, kind-but-honest critique of a plan, balancing red flags against what already matches success patterns.
