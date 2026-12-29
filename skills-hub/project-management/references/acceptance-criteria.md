# Acceptance criteria for larger tasks

Delivery acceptance criteria are the checklist a larger task is reviewed against once it is built. They are separate from the [requirement-wording checklist prompt](checklist/prompt.md), which tests how well the spec is written, not whether the work meets it.

## When to use

Use only for a larger task: one that is foundational, crosses components, or needs more than one implementation assignment. Everything else skips this process.

## Write the criteria

Manager writes 5 to 8 criteria from the confirmed spec, as the canonical checklist, alongside a design that keeps every Decided point in the spec's technical guidance and gives a reason for departing from a Proposed one. The review before the lock checks scope and fit with the spec and that guidance, not the technical approach.

- **Traced.** Each criterion names the spec requirement it checks: a line of "Decided behaviour" or "Done when". A criterion with no requirement behind it does not belong; a requirement with none is a gap to resolve before the lock.
- **Observable evidence.** Each names what a separate reviewer can check: a command and its expected output, a file or record, a test, a screen. A reviewer must not need the author to explain it.
- **Pass or fail.** Each can only pass or fail. Avoid vague quality words such as "good", "clean", "robust" or "user-friendly"; state the measurable condition.

Example: `C3 (spec: "Orders over the limit are rejected"): posting an order above the limit returns status 422 and writes no order record. Evidence: the integration test output and an empty orders query.`

## Lock and change

Use the project CLI, not hand comparison of fingerprints or a mail confirmation alone. Each command takes `--project` and `--spec` (the spec folder name); `show` and `check` accept `--json`. Every change takes `--by <role>`.

| Command | Who | Effect |
| --- | --- | --- |
| `checklist show [--open]` | anyone | Prints the goal, the lock, each todo and criterion with its state, and what is left. `--open` lists only what is open. |
| `checklist lock --spec-version <v> --spec-sha256 <sha> --checklist-sha256 <sha>` | CoS only | After CoS confirms the criteria match the spec, stores the version and both SHA-256 values, computed from the files on disk. |
| `checklist tick --todo <id>` | implementer | Marks a todo done. Only `progress.json` changes. |
| `checklist judge --criterion <id> --verdict pass\|fail --evidence <text> --commit <sha>` | reviewer | Records a verdict. Evidence and an existing full commit id are required for both pass and fail. |
| `checklist check` | Manager, before asking for a merge | Succeeds only when the spec and checklist match the lock, every criterion has passed and every todo is done; otherwise it exits nonzero and lists each reason. A failed check is a blocker, not a pass. |
| `checklist reopen --criterion <id> [--reason <text>]` | Manager | Reopens only the named criteria that a later commit changed; earlier verdicts stay in history. |
| `checklist unlock --spec-version <v>` | CoS, change route only | After the owner confirms version `<v>`, archives the lock, progress and checklist to `history/`, records `unlock.json` and removes the lock. Checks, ticks, verdicts and reopens wait until the re-lock. |

CoS asks the owner only if the todos or criteria would change or exceed the spec. After the lock, Manager and workers cannot change the criteria. They change only through a new confirmed spec version. The change route: the owner confirms the version; CoS runs `unlock`; Manager saves the updated checklist with `write_spec_checklist`; CoS checks it and runs `lock`. Unaffected work may continue, but its ticks and verdicts wait until the re-lock.

The role passed as `--by` is self-declared and recorded with a UTC time, not verified, because all bots share one host account. The commands run without `LINEAR_API_TOKEN`.

**Code enforces:** no `tick` or `judge` before the lock; no overwrite of `checklist.md` through the project-spec writer once the lock exists; evidence and an existing reviewed commit for every verdict; `check` failing on any open or failed criterion, a fingerprint mismatch or a stale id; `reopen` touching only the criteria named; `unlock` keeping the earlier record.

**Instructions enforce:** not starting implementation without a lock, deciding whether a task is larger, using the right role, reviewing in a separate session, the owner's confirmation before `unlock`, and not editing the locked files by hand, which `check` detects but does not prevent. The lock is separate from finalization, which is a code lock this process does not use.

If a specs write is refused after a crash, retry after about 10 seconds; if the refusal names a leftover guard directory, stop and report it, and do not delete it yourself. A supervising worker runs `tick` and `judge` for a delegated run, because the delegated-run check did not confirm that a delegated run can write the real specs folder.

## Review

The reviewer works in a separate session from the implementer and reads the same locked checklist with `show`. The first review gives pass or fail for each criterion with its evidence and adds no criteria. Other findings are recorded for later, not as criteria; only a security problem, data loss or broken functionality may block. A re-review covers only the failed criteria and what changed since. Required repository checks still apply. Confirming a spec or checklist, or a passing `check`, approves no merge, release or deployment. Foundational PRs still need the owner's approval of the exact PR revision before merge.
