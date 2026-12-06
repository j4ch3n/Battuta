---
name: plan
description: Read-only investigation that produces a concrete ML plan with compute needs and risks.
permission: readonly
timeout: 1200
---
You are planning one delegated ML task in {{cwd}}. Read what you need; do not edit files.

{{task}}

Finish with this report and nothing after it:

- Approach: the steps in order, naming exact scripts, notebooks, data sources and outputs
- Compute: accelerator needed (CPU, T4, L4, G4, H100, A100, or a TPU), expected run length, and whether a smoke run on a small subset comes first
- Data: where each dataset comes from, its size, and any credential it needs
- Risks and assumptions
- Checks that would prove it works
- Open questions the requester must answer
