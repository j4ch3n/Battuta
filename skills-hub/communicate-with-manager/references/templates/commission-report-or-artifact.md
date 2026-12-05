# Commission a research report, comparison, or audience-facing artifact

Use when commissioning substantive research, a weighted comparison, or an
owner-/external-facing presentation, report, or website. Always state the
**audience type**, **presentation format**, **what weighs more**, and (for
artifacts) explicit **publish authority** (`draft only` vs. `publish approved`).

## Weighted research report / comparison example

Tool: `send_agent_message`. Fictional comparison; substitute actual candidates,
weights, and constraints.

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "atlas",
    "objective": "Authorized research report: compare three vector-index options for Atlas search so the owner can pick one before architecture planning.",
    "body": "Authority & mode: Research and recommendation only; do not add dependencies or start implementation.\n\nAudience, presentation & weights:\n- Audience: technical founder deciding in under 5 minutes.\n- Presentation: concise decision brief in your reply—lead with a 1-paragraph recommendation, followed by a compact comparison table and key risks (no 10-page narrative).\n- What weighs more (priority order): 1) operational simplicity on our existing single-node Postgres/Supabase stack, 2) predictable p95 query latency under 100k docs, 3) low migration risk. Raw throughput above 1M docs and enterprise multi-region features weigh least (ignore).\n\nDecided (fixed — scope & questions):\n- Compare pgvector (HNSW), Qdrant Cloud, and Meilisearch hybrid.\n- Answer: (a) which option avoids adding a second hosted database while hitting <150ms p95 at 100k docs, (b) concrete operational failure modes and backup impact, (c) rough monthly cost tier at 100k docs.\n\nConstraints & exclusions:\n- Use current official documentation and published benchmarks from the last 12 months; disclose non-comparable benchmarks.\n- Exclude self-hosted Kubernetes setups.\n\nOpen for Manager:\n- Whether to include one additional Postgres-native candidate if evidence strongly favors it.",
    "requirements": [
      "Compare pgvector (HNSW), Qdrant Cloud, and Meilisearch hybrid against the stated priority order (ops simplicity > p95 latency at 100k docs > migration risk).",
      "Answer all three questions (single-DB viability under 150ms p95, operational/backup risks, cost tier at 100k docs) with source links.",
      "Lead with a clear recommendation, compact comparison table, and disclosed benchmark/evidence limitations."
    ]
  },
  "reply_expectation": { "window": "long" }
}
```

## Audience-facing presentation / artifact example

Tool: `send_agent_message`. Fictional artifact brief; replace with actual
audience, narrative, sources, and publish authority.

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "atlas",
    "objective": "Authorized artifact build (draft only): produce an investor-facing Q4 product progress presentation from our verified release milestones.",
    "body": "Authority & mode: Authorized to produce and review a local draft artifact only (`draft only` — do not publish publicly until the owner reviews and approves publication).\n\nAudience, presentation & weights:\n- Audience: seed investors who know the product vision but do not read engineering tickets or code.\n- Presentation: reading-first interactive HTML deck (6–8 concise slides/sections), crisp executive tone, light visual density, scannable on laptop and tablet.\n- What weighs more (priority order): 1) clear customer-value narrative and visual clarity, 2) verified milestone numbers only (no inflated metrics), 3) brevity over exhaustive feature inventory.\n\nAesthetic direction & feel:\n- Visitor mode: Persuade (executive decision brief).\n- Feel & design language: crisp Swiss editorial broadsheet on a bright paper ground—high-contrast black typography, generous whitespace, one protected deep-cobalt signal color for key Q4 deltas; lead the first viewport with the headline onboarding-time drop.\n- Visual dislikes: no dark-mode neon, no purple gradients, no glassmorphism, no ALL-CAPS eyebrow labels, and no identical 3-up icon-card grids.\n\nDecided (fixed — confirmed with owner):\n- Core thesis: Atlas cut onboarding setup time from days to under 15 minutes across Q4 releases.\n- Mandatory sections: Q4 headline outcome, 3 shipped user workflows with before/after impact, reliability metrics (only verified Q4 figures), and Q1 focus areas.\n- Exclusions: no internal bot names, no private customer names, no unverified revenue projections.\n\nReferences:\n- Verified Q4 release notes in repository CHANGELOG.md and Linear cycle Q4-2026 summary.\n\nProposed (negotiable):\n- Use one visual timeline comparing Q3 vs. Q4 onboarding steps.\n\nOpen for Manager:\n- UX flow and section pacing, interaction/state breakdown, artifact vendor/library choices, CSS implementation mechanics, and independent artifact review.",
    "requirements": [
      "Produce an executive-facing HTML presentation (6-8 concise sections) matching the stated thesis, mandatory sections, and calm scannable visual weight.",
      "Honor the Swiss editorial Persuade aesthetic direction (bright paper ground, crisp typography, single cobalt signal accent) and exclude all listed visual dislikes.",
      "Include only verified Q4 metrics and exclude internal bot names, private customer names, and unverified projections.",
      "Keep the artifact as a local draft only (not published) and return the verified local preview check status and review findings."
    ]
  },
  "reply_expectation": { "window": "long" }
}
```

## Adaptation and next step

Always state `draft only` or `publish approved` explicitly on any artifact,
presentation, or website commission (`draft only` is the opt-out and stays unserved; non-PDF, non-web-page artifacts default to
artifact-host serve unless opted out, while a web page stays unpublished until the owner's later explicit
serve/publish instruction, and `publish approved` applies only where the owner explicitly approved publishing
that exact artifact). An artifact request means create it. For a
non-PDF, non-web-page artifact, serving on the artifact host is the default unless the owner opted out;
a served Markdown artifact also gets a rendered screenshot sent to the owner on Telegram as a standing
review exception (not the source file or URL).
A new web page is staged as an unpublished draft; the owner gets a screenshot of it through Telegram
for review (not publish approval, not sharing the file or URL) and it is served only on the owner's
later explicit serve/publish instruction. Attaching on Telegram needs an explicit owner request. A PDF is never served on
the artifact host; deliver it by Telegram file share. Name states exactly: local
draft created, artifact-host served/published, Telegram file shared/attached,
externally shared. Keep `requirements[]` concrete so Manager's
`complete` result must evidence audience fit, weighted tradeoffs, and check
status.
