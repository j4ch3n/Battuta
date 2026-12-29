---
name: "specify"
description: "Write a one-page spec from a discussed requirement, for the owner to approve."
compatibility: "Uses project-management workspace locations and existing file tools"
---

## Project-context binding

Read [Workspace binding](../../SKILL.md#workspace-binding) first. Use [the specification template](template.md) and save the spec through the project-spec tools as a complete version.

## Before writing

Discuss the requirement until the problem, goal, scope, exclusions and decided behaviour are clear. Ask about gaps one or two at a time, most important first. When it is unclear whether a technical remark is a requirement or a passing thought, ask before writing it down.

## Writing

- Fill the template in plain sentences, one page at most. Delete sections with nothing in them.
- Describe what the result must be and how someone would see it, not how to build it. Do not add a design, components or data models.
- Keep the owner's own words for the goal and for anything they stressed.
- Put every technical point the owner raised under "Technical guidance from the owner": quote it, add a one-line reading, and mark it **Decided**, **Proposed** or **Open**. Record only what was said; do not expand it into a design.
- Note each trade-off in the section it belongs to: what was chosen, over what, why, and what it gives up.
- Write each line of "Decided behaviour" so that a pass/fail criterion can trace to it.
- List what is still unknown under "Open questions", with who decides it and whether it blocks approval.

## Finish

Save the spec, read back the saved version, and ask for approval of that exact version. A question that blocks approval is answered first, in a new version. Changes after approval are a new version, approved again.
