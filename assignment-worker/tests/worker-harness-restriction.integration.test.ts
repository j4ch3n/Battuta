import { createHash } from "node:crypto";
import { existsSync, promises as fs, readdirSync, readFileSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { registerProjectDelegate, routeThroughLauncher } from "../project-delegate.ts";
import { settings } from "./fixtures.ts";
import { createProjectsFixture, type ProjectsFixture } from "./project-fixture.ts";

// The real pi-harness-delegate, from this assignment-worker's own devDependency install (exact pin, lockfile), copied per
// test so every load starts from a fresh registry, and loaded through the same jiti path registerProjectDelegate uses.
// Only the binaries it would start are stubbed. No fallback path: a missing install or a version that differs from the
// worker bot's pin fails the suite.
const here = dirname(fileURLToPath(import.meta.url));
const packageSource = join(here, "../node_modules/pi-harness-delegate");

/** A sha256 over every file of the installed package (through its symlink), so any write into it is caught. */
function treeHash(root: string): string {
  const hash = createHash("sha256");
  for (const rel of readdirSync(root, { recursive: true }).map(String).sort()) {
    const file = join(root, rel);
    if (statSync(file).isFile()) hash.update(`${rel}\0`).update(readFileSync(file)).update("\0");
  }
  return hash.digest("hex");
}
const installedBefore = treeHash(packageSource);
const botPins = [
  ...readFileSync(join(here, "../../bots/worker-coder/bot.toml"), "utf8").matchAll(
    /npm:pi-harness-delegate@([^"\s]+)/g,
  ),
].map((match) => match[1]);
const installedVersion = existsSync(join(packageSource, "extensions/index.ts"))
  ? (JSON.parse(readFileSync(join(packageSource, "package.json"), "utf8")) as { version: string })
      .version
  : undefined;
const declaredVersion = (
  JSON.parse(readFileSync(join(here, "../package.json"), "utf8")) as {
    devDependencies?: Record<string, string>;
  }
).devDependencies?.["pi-harness-delegate"];

const CLAUDE_PROXY = "/stub/claude-proxy.js";
const AGY_PROXY = "/stub/agy-proxy.js";
const TABLE = {
  ...settings().delegate,
  models: {
    coder: {
      implement: { harness: "claude", model: "model-a" },
      review: { harness: "agy", model: "model-b" },
    },
  },
} as never;

type Handler = (args: string, ctx: unknown) => Promise<void>;
type Tool = {
  execute: (...args: unknown[]) => Promise<{ details: Record<string, unknown> }>;
};
type Registry = {
  HARNESSES: Record<string, { name: string; binary: string }>;
  getHarness: (name: string) => { name: string } | undefined;
};

/** The packages the delegate package imports at runtime, resolved from pi's own installation. */
function hostAliases(): Record<string, string> {
  const piUrl = import.meta.resolve("@earendil-works/pi-coding-agent");
  const fromPi = createRequire(new URL("../package.json", piUrl));
  return {
    "@earendil-works/pi-coding-agent": fileURLToPath(piUrl),
    "@earendil-works/pi-tui": fromPi.resolve("@earendil-works/pi-tui"),
    typebox: fromPi.resolve("typebox"),
  };
}

const binding = {
  type: "custom",
  customType: "assignment-binding",
  data: {
    project: "atlas",
    assignment_id: "0123abcd",
    claimed_at: "2026-11-19T10:00:00Z",
    difficulty: "medium",
  },
};

let fixture: ProjectsFixture;
let agentDir: string;
let work: string;
let launchLog: string;
let profileDir: string;
let packageDir: string;
const cleanups: (() => Promise<void> | void)[] = [];

afterAll(() => {
  // The installed package must be byte-for-byte what it was before the suite ran.
  expect(treeHash(packageSource)).toBe(installedBefore);
});

beforeEach(async () => {
  fixture = await createProjectsFixture();
  work = await fs.mkdtemp(join(tmpdir(), "worker-harness-"));
  agentDir = join(work, "agent");
  launchLog = join(work, "launches.jsonl");
  profileDir = join(work, "profile");
  packageDir = join(profileDir, "npm/node_modules/pi-harness-delegate");
  await fs.mkdir(join(work, "bin"), { recursive: true });
  // The install is a pnpm symlink: copy from its real folder, so each test writes only its own copy.
  await fs.cp(await fs.realpath(packageSource), packageDir, { recursive: true });
  // Every harness CLI is a stub that only reports a version, so the package's detection finds all of them.
  for (const name of ["claude", "codex", "opencode", "amp", "devin", "agy"]) {
    const file = join(work, "bin", name);
    await fs.writeFile(file, `#!/bin/sh\necho "${name} 1.0.0"\n`, { mode: 0o755 });
  }
  vi.stubEnv("PATH", `${join(work, "bin")}:${process.env.PATH}`);
  vi.stubEnv("PI_CODING_AGENT_DIR", agentDir);
});
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  await fixture.dispose();
  await fs.rm(work, { recursive: true, force: true });
});

/** The stub launcher records what each run would start and exits, so nothing real is ever run. */
async function writeLauncher(): Promise<string> {
  const launcher = join(work, "launcher.mjs");
  await fs.writeFile(
    launcher,
    `import { appendFileSync } from "node:fs";\nappendFileSync(${JSON.stringify(launchLog)}, JSON.stringify(process.argv.slice(2)) + "\\n");\nprocess.exit(1);\n`,
  );
  return launcher;
}

async function launches(): Promise<string[][]> {
  const text = await fs.readFile(launchLog, "utf8").catch(() => "");
  return text
    .split("\n")
    .filter(Boolean)
    .map((line) => JSON.parse(line) as string[]);
}

/** Launches that are not the claude or agy proxy under the worker's own Node. */
const strays = async () =>
  (await launches()).filter(
    (argv) => !(argv[0] === process.execPath && [CLAUDE_PROXY, AGY_PROXY].includes(argv[1])),
  );

const jitiFor = async () => {
  const { createJiti } = await import("jiti");
  return createJiti(import.meta.url, { alias: hostAliases(), fsCache: false });
};

async function start(edit?: (registryText: string) => string, table: unknown = TABLE) {
  if (edit) {
    const file = join(packageDir, "extensions/harnesses/registry.ts");
    const before = await fs.readFile(file, "utf8");
    const after = edit(before);
    expect(after).not.toBe(before);
    await fs.writeFile(file, after);
  }
  const tools = new Map<string, Tool>();
  const commands = new Map<string, Handler>();
  const handlers = new Map<string, ((event: unknown, ctx: unknown) => unknown)[]>();
  const target = {
    registerTool: (tool: { name: string }) => tools.set(tool.name, tool as unknown as Tool),
    registerCommand: (name: string, options: { handler: Handler }) =>
      commands.set(name, options.handler),
    on: (event: string, handler: (event: unknown, ctx: unknown) => unknown) =>
      handlers.set(event, [...(handlers.get(event) ?? []), handler]),
    exec: vi.fn(() => Promise.resolve({ stdout: "", stderr: "", code: 0, killed: false })),
    sendMessage: vi.fn(),
    appendEntry: vi.fn(),
  };
  const pi = new Proxy(target, {
    get: (object, property) =>
      property in object ? object[property as keyof typeof object] : () => undefined,
  }) as unknown as ExtensionAPI;
  const log = vi.fn();
  const handle = await registerProjectDelegate(pi, {
    profileDir,
    projectsRoot: fixture.projectsRoot,
    proxyPath: CLAUDE_PROXY,
    agyProxyPath: AGY_PROXY,
    launcherPath: await writeLauncher(),
    log,
    limits: () => ({ maxRuns: 3, inactivityMs: 300_000 }),
    delegate: () => ({ settings: table as never, workerType: "coder" }),
  });
  const ctx = {
    cwd: fixture.atlasCode,
    hasUI: false,
    ui: { notify: vi.fn() },
    isProjectTrusted: () => false,
    sessionManager: {
      getSessionFile: () => "/sessions/one.jsonl",
      getEntries: () => [binding],
    },
  } as unknown as ExtensionContext;
  for (const handler of handlers.get("session_start") ?? [])
    await handler({ type: "session_start", reason: "startup" }, ctx);
  cleanups.push(async () => {
    for (const handler of handlers.get("session_shutdown") ?? []) await handler({}, ctx);
  });
  const registry = await (
    await jitiFor()
  ).import<Registry>(join(packageDir, "extensions/harnesses/registry.ts"));
  return { tools, commands, log, handle, registry, ctx, exec: target.exec };
}

/** What a headless typed command wrote to stderr, which is where the package and the guard report. */
function captureStderr() {
  const written: string[] = [];
  vi.spyOn(process.stderr, "write").mockImplementation((chunk: string | Uint8Array) => {
    written.push(String(chunk));
    return true;
  });
  return written;
}

/** Types `/command args`: a command the worker does not register has no handler, so nothing can run. */
async function type(command: string, args: string, table?: unknown) {
  const written = captureStderr();
  const { commands, ctx } = await start(undefined, table);
  const handler = commands.get(command);
  if (handler) await handler(args, ctx);
  return {
    stderr: written.join(""),
    launched: await launches(),
    registered: handler !== undefined,
  };
}

// Never a silent skip: a missing install, or a pin that drifts from the bot's, fails the file in CI and locally.
if (installedVersion === undefined)
  throw new Error(
    `pi-harness-delegate is not installed at ${packageSource}: run pnpm install in assignment-worker. This suite does not skip.`,
  );
if (botPins.length === 0 || botPins.some((pin) => pin !== installedVersion))
  throw new Error(
    `pi-harness-delegate installed at ${installedVersion} does not match the worker bot's pin (${botPins.join(", ") || "none"}) in bots/worker-coder/bot.toml.`,
  );
if (declaredVersion !== installedVersion)
  throw new Error(
    `assignment-worker declares pi-harness-delegate ${declaredVersion ?? "nothing"} but ${installedVersion} is installed: the devDependency must be the exact pin.`,
  );

describe("a worker's harnesses, with the real pi-harness-delegate", () => {
  describe("after the extension loads", () => {
    test("the registry the package reads is the routed one and holds exactly claude and agy", async () => {
      const { registry } = await start();
      expect(registry.HARNESSES.claude.binary).toBe(process.execPath);
      expect(Object.keys(registry.HARNESSES).sort()).toEqual(["agy", "claude"]);
    });

    test.each(["codex", "opencode", "amp", "omp", "devin"])(
      "getHarness is undefined for %s",
      async (name) => {
        const { registry } = await start();
        expect(registry.getHarness(name)).toBeUndefined();
      },
    );

    test.each(["claude", "agy"])("getHarness still resolves %s", async (name) => {
      const { registry } = await start();
      expect(registry.getHarness(name)?.name).toBe(name);
    });

    test("delegate_modes reports no default harness", async () => {
      const { tools, ctx } = await start();
      const { details } = await tools
        .get("delegate_modes")!
        .execute("id", {}, undefined, vi.fn(), ctx);
      expect(details).not.toHaveProperty("defaultHarness");
    });
  });

  describe("a registry that does not have what the worker needs", () => {
    test.each([
      ["devin is missing", (text: string) => text.replace("  devin: devinHarness,\n", "")],
      [
        "devin cannot parse ACP lines",
        (text: string) =>
          text.replace("devin: devinHarness,", "devin: { ...devinHarness, parseLine: undefined },"),
      ],
      [
        "devin cannot extract a result",
        (text: string) =>
          text.replace(
            "devin: devinHarness,",
            "devin: { ...devinHarness, extractResult: undefined },",
          ),
      ],
      ["claude is missing", (text: string) => text.replace("  claude: claudeHarness,\n", "")],
      [
        "claude cannot build its arguments",
        (text: string) =>
          text.replace(
            "claude: claudeHarness,",
            "claude: { ...claudeHarness, buildArgs: undefined },",
          ),
      ],
    ])(
      "refuses delegation with a clear error when %s, and the extension still loads",
      async (_name, edit) => {
        const { tools, commands, log, handle } = await start(edit);
        expect(handle).toBeUndefined();
        expect(log).toHaveBeenCalledTimes(1);
        expect(log).toHaveBeenCalledWith(
          expect.stringMatching(/delegate and delegate_modes are NOT registered/),
        );
        expect([...tools.keys()]).toEqual([]);
        expect([...commands.keys()]).toEqual([]);
      },
    );
  });

  describe("typed /delegate and /claude start no run; the delegate tool runs only the table's rows", () => {
    // Typed, in a worker session, every one of these starts nothing: neither command is registered.
    const typedInputs = [
      "--mode=implement fix it",
      "--mode=implement --mode=security-audit fix it",
      "--mode=review --mode=implement fix it",
      "--MODE=security-audit fix it",
      'explain "--mode=security-audit" fix it',
      "review fix it",
      "--harness=codex fix it",
      "--mode=implement --model=opus fix it",
      "rerun run_0123456789abcdef",
      "rerun --resume",
      "--mode=implement --resume=s-codex continue",
    ];

    test.each(typedInputs)("typed /delegate and /claude with %j start no run", async (args) => {
      for (const command of ["delegate", "claude"]) {
        const { launched, registered } = await type(command, args);
        expect(registered).toBe(false);
        expect(launched).toEqual([]);
      }
    });

    test.each([
      ["implement", CLAUDE_PROXY, "model-a"],
      ["review", AGY_PROXY, "model-b"],
    ])("the delegate tool runs the %s row on its table harness", async (mode, proxy, model) => {
      const { tools, ctx } = await start();
      await tools
        .get("delegate")!
        .execute("id", { mode, task: "fix it" }, undefined, vi.fn(), ctx)
        .catch(() => undefined);
      await vi.waitFor(async () => expect(await launches()).toHaveLength(1));
      const [argv] = await launches();
      expect(argv.slice(0, 2)).toEqual([process.execPath, proxy]);
      expect(argv).toContain(model);
    });

    test("the delegate tool with a template naming codex starts only claude", async () => {
      const templates = join(agentDir, "delegate/templates");
      await fs.mkdir(templates, { recursive: true });
      await fs.writeFile(
        join(templates, "implement.md"),
        "---\nname: implement\ndescription: custom\nharnesses: codex\npermissionMode: acceptEdits\ndefaultTask: do it\n---\nWork on the task.\n",
      );
      const { tools, ctx } = await start();
      await tools
        .get("delegate")!
        .execute("id", { mode: "implement", task: "fix it" }, undefined, vi.fn(), ctx)
        .catch(() => undefined);
      await vi.waitFor(async () => expect(await launches()).toHaveLength(1));
      expect(await strays()).toEqual([]);
    });
  });

  describe("the launcher routing", () => {
    test.each(["codex", "opencode", "amp", "devin", "other"])(
      "%s cannot build its arguments, so nothing can start",
      (name) => {
        const harness = {
          binary: name,
          buildArgs: () => ["exec"],
          buildAcpArgs: () => ["acp"],
        };
        routeThroughLauncher({ [name]: harness }, { launcher: "/opt/launcher.js", proxies: {} });
        const message = `Delegation cannot start: ${name} is not available to workers`;
        expect(() => harness.buildArgs()).toThrow(message);
        expect(() => harness.buildAcpArgs()).toThrow(message);
      },
    );

    test.each(["claude", "agy"])("%s still builds launcher arguments", (name) => {
      const harness = { binary: name, buildArgs: () => ["run"] };
      routeThroughLauncher(
        { [name]: harness },
        { launcher: "/opt/launcher.js", proxies: { [name]: "/opt/proxy.js" } },
      );
      expect(harness.buildArgs()).toEqual([
        "/opt/launcher.js",
        process.execPath,
        "/opt/proxy.js",
        "run",
      ]);
    });
  });
});
