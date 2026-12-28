# Stale specs lock

The project-spec writers (Python and TypeScript) and the `battuta-project checklist` commands serialize writes to a project's specs folder with a lock. This reference owns what happens when a process crashes while holding that lock.

## Behaviour

If a process crashes while holding the specs lock, checklist and spec writes may be refused for up to about 10 seconds; retry after that.

Takeover of a stale lock is guarded: waiters take the guard directory `<realpath(specs)>.lock.guard` (the same name in the Python and TypeScript writers), re-check staleness under it, and only then remove the lock.

## Limits

Stated in full:

1. A holder paused for more than 10 seconds without refreshing can lose its lock.
2. A crash while holding the guard needs manual removal of the leftover guard directory, and waiters refuse, naming it, until it is removed.
3. A holder that releases between a takeover's stale re-check and its removal can let that removal take a fresh lock taken by a third waiter.

These limits are disclosed, not proven away.

## What to do

- Retry the command after about 10 seconds.
- If the refusal names a leftover guard directory, stop and report it, and do not delete it yourself. Limit 2 applies: the directory needs manual removal, which is the recovery step.
