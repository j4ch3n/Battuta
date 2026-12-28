import assert from "node:assert/strict";
import { mkdir, readFile, rm, stat, symlink, writeFile } from "node:fs/promises";
import { join } from "node:path";
import lockfile from "proper-lockfile";
import { test } from "vitest";
import { fixture, input } from "./fixtures.ts";

const LOCKED = /checklist is locked.*unlock/is;

async function locked(content = "{}\n") {
  const f = await fixture();
  await f.cos.initSpec(input);
  const saved = await f.manager.writeChecklist(input);
  const specs = join(f.projects, "atlas/specs");
  const lockJson = join(specs, "api-design/lock.json");
  if (content !== "") await writeFile(lockJson, content);
  return { f, saved, specs, lockJson };
}

test("a checklist change is refused once lock.json exists, and checklist.md is not written", async () => {
  const { f, saved } = await locked();
  try {
    await assert.rejects(f.manager.writeChecklist({ ...input, content: "Replacement" }), LOCKED);
    assert.equal(await readFile(saved.path, "utf8"), input.content);
    assert.equal((await stat(saved.path)).mode & 0o777, 0o600);
    assert.equal(
      (await f.manager.describeSpec("atlas", input.name)).spec.checklist!.sha256,
      saved.sha256,
    );
  } finally {
    await f.cleanup();
  }
});

test("a mode-only checklist change (finalization) is refused once lock.json exists", async () => {
  const { f, saved } = await locked();
  try {
    await assert.rejects(
      f.cos.finalizeSpec({ project: "atlas", name: input.name, decision: "go", rationale: "Ship" }),
      LOCKED,
    );
    assert.equal((await stat(saved.path)).mode & 0o777, 0o600);
    assert.equal((await f.cos.describeSpec("atlas", input.name)).has_decision, false);
  } finally {
    await f.cleanup();
  }
});

test("a checklist change is allowed before lock.json exists", async () => {
  const f = await fixture();
  try {
    await f.cos.initSpec(input);
    await f.manager.writeChecklist(input);
    const next = await f.manager.writeChecklist({ ...input, content: "Replacement" });
    assert.equal(await readFile(next.path, "utf8"), "Replacement");
  } finally {
    await f.cleanup();
  }
});

test("a checklist change is allowed while unlocked (unlock.json, no lock.json) and refused again after a new lock", async () => {
  const { f, saved, specs, lockJson } = await locked();
  try {
    // The state the unlock command leaves: lock.json removed, a pending unlock.json recorded.
    await rm(lockJson);
    await writeFile(
      join(specs, "api-design/unlock.json"),
      JSON.stringify({
        target_version: "v2",
        archived_to: "history/x",
        unlocked_by: "cos",
        unlocked_at: "2026-12-28T10:00:00Z",
      }),
    );
    const next = await f.manager.writeChecklist({
      ...input,
      content: "Replacement while unlocked",
    });
    assert.equal(await readFile(saved.path, "utf8"), "Replacement while unlocked");
    assert.notEqual(next.sha256, saved.sha256);
    assert.equal(
      (await f.manager.describeSpec("atlas", input.name)).spec.checklist!.sha256,
      next.sha256,
    );
    await writeFile(lockJson, "{}\n");
    await assert.rejects(f.manager.writeChecklist({ ...input, content: "Again" }), LOCKED);
    assert.equal(await readFile(saved.path, "utf8"), "Replacement while unlocked");
  } finally {
    await f.cleanup();
  }
});

test("documents other than checklist.md are unaffected by lock.json", async () => {
  const { f, saved } = await locked();
  try {
    const review = await f.manager.writeReview({
      ...input,
      spec_version: "v1",
      checklist_sha256: saved.sha256,
    });
    assert.equal(await readFile(review.path, "utf8"), input.content);
    await f.cos.updateSpec({ ...input, content: "Second version" });
    assert.equal(await readFile(saved.path, "utf8"), input.content);
  } finally {
    await f.cleanup();
  }
});

test("lock.json is read only while the specs lock is held", async () => {
  const { f, saved, specs, lockJson } = await locked("");
  const release = await lockfile.lock(specs);
  let settled = false;
  try {
    const writing = f.manager.writeChecklist({ ...input, content: "Replacement" }).finally(() => {
      settled = true;
    });
    const outcome = writing.then(
      () => undefined,
      (error: Error) => error,
    );
    await new Promise((resolve) => setTimeout(resolve, 150));
    assert.equal(settled, false, "the writer must wait for the specs lock");
    // lock.json appears only after the writer started waiting. A check before the lock
    // was taken would have missed it; the refusal proves the check ran under the lock.
    await writeFile(lockJson, "{}\n");
    await release();
    assert.match(String(await outcome), LOCKED);
    assert.equal(await readFile(saved.path, "utf8"), input.content);
  } finally {
    await release().catch(() => undefined);
    await f.cleanup();
  }
});

test.each([
  ["a directory", async (path: string) => mkdir(path)],
  ["a symlink", async (path: string) => symlink("/dev/null", path)],
])(
  "an unreadable lock.json (%s) is an error and checklist.md is not written",
  async (_label, make) => {
    const { f, saved, lockJson } = await locked("");
    try {
      await make(lockJson);
      await assert.rejects(f.manager.writeChecklist({ ...input, content: "Replacement" }));
      assert.equal(await readFile(saved.path, "utf8"), input.content);
    } finally {
      await f.cleanup();
    }
  },
);
