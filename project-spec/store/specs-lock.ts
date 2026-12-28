import { mkdir, realpath, rmdir, stat } from "node:fs/promises";
import lockfile from "proper-lockfile";

// The specs lock is proper-lockfile's directory `<realpath(specs)>.lock`, shared with the Python writer
// (project-context-cli battuta_project/specs_lock.py). A lock whose mtime is older than STALE_MS is stale.
// proper-lockfile would take a stale lock by stat, rmdir, mkdir, so two waiters that saw the same stale lock
// could both remove and take it. It is told the lock never goes stale, and the takeover is done here under
// a guard directory, `<realpath(specs)>.lock.guard`, that the Python writer uses too: only the holder of the
// guard may remove a stale lock, after checking again under the guard that it is still stale. A guard left
// behind by a crashed process is never taken over: waiters refuse with an error naming it.
const RETRIES = { retries: 40, minTimeout: 10, maxTimeout: 100, factor: 1.2 };
const STALE_MS = 10000;
const UPDATE_MS = STALE_MS / 2;
const NEVER_STALE_MS = Number.MAX_SAFE_INTEGER; // for proper-lockfile only; the refresh stays at UPDATE_MS

/** Test seam: awaited right after a waiter has checked whether the lock directory is stale. */
export interface LockHooks {
  afterStaleCheck?: (stale: boolean) => Promise<void>;
}

const missing = (error: unknown) => (error as NodeJS.ErrnoException).code === "ENOENT";

async function isStale(lockDir: string) {
  try {
    return (await stat(lockDir)).mtimeMs < Date.now() - STALE_MS;
  } catch (error) {
    if (missing(error)) return false;
    throw error;
  }
}

/** Remove a stale lock under the guard. Returns the guard path when another waiter holds the guard. */
async function takeOver(lockDir: string, hooks: LockHooks) {
  const stale = await isStale(lockDir);
  await hooks.afterStaleCheck?.(stale);
  if (!stale) return undefined;
  const guard = `${lockDir}.guard`;
  try {
    await mkdir(guard);
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "EEXIST") return guard;
    throw error;
  }
  try {
    if (await isStale(lockDir)) await rmdir(lockDir).catch(() => undefined);
  } finally {
    await rmdir(guard).catch((error) => {
      if (!missing(error)) throw error;
    });
  }
  return undefined;
}

const delay = (attempt: number) =>
  Math.min(RETRIES.minTimeout * RETRIES.factor ** attempt, RETRIES.maxTimeout);

/** Take the specs lock; the returned function releases it. */
export async function acquireSpecsLock(specs: string, hooks: LockHooks = {}) {
  const lockDir = `${await realpath(specs)}.lock`;
  for (let attempt = 0; ; attempt++) {
    const guard = await takeOver(lockDir, hooks);
    if (guard !== undefined) {
      if (attempt >= RETRIES.retries)
        throw new Error(
          `Could not take the specs lock: the takeover guard ${guard} is held; if no command is running, a crashed command left it behind and it needs manual removal`,
        );
      await new Promise((resolve) => setTimeout(resolve, delay(attempt)));
      continue;
    }
    try {
      return await lockfile.lock(specs, {
        retries: RETRIES,
        stale: NEVER_STALE_MS,
        update: UPDATE_MS,
      });
    } catch (error) {
      // The holder may have gone stale while we waited: take it over under the guard.
      if ((error as NodeJS.ErrnoException).code !== "ELOCKED" || attempt >= RETRIES.retries)
        throw error;
      if (!(await isStale(lockDir))) throw error;
    }
  }
}
