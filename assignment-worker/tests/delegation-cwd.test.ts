import { promises as fs } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import {
  FIXED_DIRS,
  preapprovedDirs,
  resolveAddDirs,
  resolveDelegationCwd,
  sanitizedGitEnv,
} from "../delegation-cwd.ts";
import { createProjectsFixture, type ProjectsFixture } from "./project-fixture.ts";

let fixture: ProjectsFixture;
beforeEach(async () => {
  fixture = await createProjectsFixture();
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await fixture.dispose();
});

const ASSIGNMENT = "0123abcd";
const resolve = async (project: string, cwd?: string) =>
  (
    await resolveDelegationCwd({
      project,
      assignmentId: ASSIGNMENT,
      cwd,
      projectsRoot: fixture.projectsRoot,
    })
  ).cwd;

test("without cwd the run uses the project's code folder", async () => {
  expect(await resolve("atlas")).toBe(join(fixture.projectsRoot, "atlas", "code"));
});

test("a worktree of the project's repository replaces the code folder as cwd", async () => {
  expect(await resolve("atlas", fixture.atlasWorktree)).toBe(fixture.atlasWorktree);
});

test("the code folder of each project is resolved from that project only", async () => {
  expect(await resolve("bravo")).toBe(join(fixture.projectsRoot, "bravo", "code"));
});

test("the error names the project and says no default directory is used", async () => {
  const error = await resolve("nosuch").catch((caught: unknown) => caught);
  expect(error).toBeInstanceOf(Error);
  expect((error as Error).message).toMatch(
    /^Delegation cannot start: project "nosuch" has no registered folder/,
  );
  expect((error as Error).message).toContain("No default directory is used.");
});

test("a project without a project.yaml cannot resolve a code folder", async () => {
  await fs.rm(join(fixture.projectsRoot, "bravo", "project.yaml"));
  await expect(resolve("bravo")).rejects.toThrow('project "bravo" has no project.yaml');
});

test("a missing code folder fails clearly", async () => {
  await fs.rm(join(fixture.projectsRoot, "bravo", "code"), { recursive: true });
  await expect(resolve("bravo")).rejects.toThrow('project "bravo" code folder');
});

test("a symlinked code folder is never used as cwd", async () => {
  const code = join(fixture.projectsRoot, "bravo", "code");
  await fs.rename(code, join(fixture.home, "moved-code"));
  await fs.symlink(join(fixture.home, "moved-code"), code);
  await expect(resolve("bravo")).rejects.toThrow("must be a real directory, not a symlink");
});

test.each(["", "..", "../atlas", "atlas/../bravo", "/", "/x/../y"])(
  "a project name %j that escapes the projects folder is refused",
  async (project) => {
    await expect(resolve(project)).rejects.toThrow("Delegation cannot start");
  },
);

test.each([
  ["a relative path", "relative/worktree"],
  ["an empty string", ""],
])("a cwd given as %s is refused before any cwd is returned", async (_label, worktree) => {
  await expect(resolve("atlas", worktree)).rejects.toThrow("must be an absolute path");
});

test("a cwd that does not exist fails clearly", async () => {
  const missing = join(fixture.home, "worktrees", "missing");
  await expect(resolve("atlas", missing)).rejects.toThrow(
    `cwd "${missing}" for project "atlas" does not exist`,
  );
});

test.each([
  [
    "a plain directory",
    async () => (await fs.mkdir(join(fixture.home, "plain")), join(fixture.home, "plain")),
  ],
  [
    "a subdirectory of a worktree",
    async () => (
      await fs.mkdir(join(fixture.atlasWorktree, "nested")),
      join(fixture.atlasWorktree, "nested")
    ),
  ],
  ["another project's worktree", async () => fixture.bravoWorktree],
  [
    "another assignment's work folder",
    async () => (
      await fs.mkdir(join(fixture.projectsRoot, "atlas", "work", "89abcdef"), { recursive: true }),
      join(fixture.projectsRoot, "atlas", "work", "89abcdef")
    ),
  ],
])("%s is accepted as an explicit cwd", async (_label, make) => {
  const path = await make();
  expect(await resolve("atlas", path)).toBe(path);
});

test("a code folder without .git is initialized on demand with an initial commit", async () => {
  await fs.rm(join(fixture.bravoCode, ".git"), { recursive: true, force: true });
  expect(await resolve("bravo", fixture.bravoCode)).toBe(fixture.bravoCode);
  await expect(fs.stat(join(fixture.bravoCode, ".git"))).resolves.toBeDefined();
});

test("sanitizedGitEnv removes every GIT_ variable and keeps the rest", () => {
  expect(
    sanitizedGitEnv({ PATH: "/bin", HOME: "/home/w", GIT_DIR: "/x", GIT_COMMON_DIR: "/y" }),
  ).toEqual({ PATH: "/bin", HOME: "/home/w" });
});

test("the bound assignment's work folder is accepted as cwd", async () => {
  expect(await resolve("atlas", fixture.atlasWork)).toBe(fixture.atlasWork);
});

test("a symlink to an existing folder is resolved, and the real path is the cwd", async () => {
  const target = join(fixture.home, "client-repo");
  await fs.mkdir(target);
  const link = join(fixture.home, "client-link");
  await fs.symlink(target, link);
  expect(await resolve("atlas", link)).toBe(await fs.realpath(target));
});

test("a file is refused as cwd, since the run must start in a folder", async () => {
  const file = join(fixture.home, "note.txt");
  await fs.writeFile(file, "x");
  await expect(resolve("atlas", file)).rejects.toThrow(
    `Delegation cannot start: cwd "${file}" is not a directory`,
  );
});

test("without cwd the run uses the code folder and still returns the work folder", async () => {
  expect(
    await resolveDelegationCwd({
      project: "atlas",
      assignmentId: ASSIGNMENT,
      projectsRoot: fixture.projectsRoot,
    }),
  ).toEqual({
    cwd: fixture.atlasCode,
    codeFolder: fixture.atlasCode,
    workFolder: fixture.atlasWork,
  });
});

test.each(["", "0123ABCD", "../x", "0123abcd0"])(
  "an assignment id %j that is not 8 lowercase hex digits is refused",
  async (assignmentId) => {
    await expect(
      resolveDelegationCwd({ project: "atlas", assignmentId, projectsRoot: fixture.projectsRoot }),
    ).rejects.toThrow("Delegation cannot start");
  },
);

describe("preapprovedDirs", () => {
  const dirs = async (cwd: string, candidates: string[]) =>
    preapprovedDirs({
      codeFolder: fixture.atlasCode,
      workFolder: fixture.atlasWork,
      cwd,
      candidates,
    });

  test("the code and work folders are always included unless one is the cwd", async () => {
    expect(
      await preapprovedDirs({
        codeFolder: fixture.atlasCode,
        workFolder: fixture.atlasWork,
        cwd: fixture.atlasWorktree,
        candidates: [],
      }),
    ).toEqual([fixture.atlasCode, fixture.atlasWork]);
    expect(
      await preapprovedDirs({
        codeFolder: fixture.atlasCode,
        workFolder: fixture.atlasWork,
        cwd: fixture.atlasCode,
        candidates: [],
      }),
    ).toEqual([fixture.atlasWork]);
  });

  test("a missing candidate is skipped", async () => {
    expect(await dirs(fixture.atlasWorktree, [join(fixture.home, "missing")])).not.toContain(
      join(fixture.home, "missing"),
    );
  });

  test("a symlinked candidate and its target appear once", async () => {
    const target = join(fixture.home, "cache");
    await fs.mkdir(target);
    await fs.symlink(target, join(fixture.home, "cache-link"));
    const result = await dirs(fixture.atlasWorktree, [target, join(fixture.home, "cache-link")]);
    expect(result.filter((dir) => dir === target)).toHaveLength(1);
    expect(result).not.toContain(join(fixture.home, "cache-link"));
  });

  test("the result never contains the cwd", async () => {
    const result = await dirs(fixture.atlasWorktree, [
      fixture.atlasWorktree,
      join(fixture.atlasWorktree, "."),
    ]);
    expect(result).not.toContain(fixture.atlasWorktree);
  });

  test("the fixed list covers the Linux and macOS temp and cache folders", () => {
    expect(FIXED_DIRS("/home/w", 1000)).toEqual(
      expect.arrayContaining([
        "/tmp",
        "/var/tmp",
        "/dev/shm",
        "/run/user/1000",
        "/home/w/.cache",
        "/home/w/.local/share",
        "/home/w/.npm",
        "/private/tmp",
        "/var/folders",
        "/home/w/Library/Caches",
      ]),
    );
  });
});

describe("resolveAddDirs", () => {
  test("an existing folder outside the project is pre-approved, resolved through symlinks and listed once", async () => {
    const drills = join(fixture.home, "herald-drills", "antigravity-recovery-check");
    await fs.mkdir(drills, { recursive: true });
    const link = join(fixture.home, "drills-link");
    await fs.symlink(drills, link);
    const real = await fs.realpath(drills);
    expect(await resolveAddDirs([drills, link])).toEqual([real]);
  });

  test("no entries means no extra folders", async () => {
    expect(await resolveAddDirs(undefined)).toEqual([]);
    expect(await resolveAddDirs([])).toEqual([]);
  });

  test.each([
    ["a relative path", "drills"],
    ["a missing folder", "/does/not/exist/anywhere"],
  ])("%s is refused before launch", async (_label, dir) => {
    await expect(resolveAddDirs([dir])).rejects.toThrow("Delegation cannot start");
  });

  test("a file is refused, since only folders can be pre-approved", async () => {
    const file = join(fixture.home, "note.txt");
    await fs.writeFile(file, "x");
    await expect(resolveAddDirs([file])).rejects.toThrow("is not a directory");
  });
});
