import { existsSync, promises as fs } from "node:fs";
import { createRequire } from "node:module";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { registerProjectDelegate, routeThroughLauncher } from "../project-delegate.ts";
import { settings } from "./fixtures.ts";
import { createProjectsFixture, type ProjectsFixture } from "./project-fixture.ts";

// The real, pinned pi-harness-delegate (a copy per test, so every load starts from a fresh registry), loaded through
// the same jiti path registerProjectDelegate uses. Only the binaries it would start are stubbed.
const PACKAGE_CANDIDATES = [
  fileURLToPath(
    new URL("../../bots/worker-coder/.pi/npm/node_modules/pi-harness-delegate", import.meta.url),
  ),
  join(homedir(), "battuta/latest/bots/worker-coder/.pi/npm/node_modules/pi-harness-delegate"),
];
const packageSource = PACKAGE_CANDIDATES.find((dir) =>
  existsSync(join(dir, "extensions/index.ts")),
);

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

beforeEach(async () => {
  fixture = await createProjectsFixture();
  work = await fs.mkdtemp(join(tmpdir(), "worker-harness-"));
  agentDir = join(work, "agent");
  launchLog = join(work, "launches.jsonl");
  profileDir = join(work, "profile");
  packageDir = join(profileDir, "npm/node_modules/pi-harness-delegate");
  await fs.mkdir(join(work, "bin"), { recursive: true });
  await fs.cp(packageSource!, packageDir, { recursive: true });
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

async function type(command: string, args: string, table?: unknown) {
  const written = captureStderr();
  const { commands, ctx } = await start(undefined, table);
  await commands.get(command)!(args, ctx);
  return { stderr: written.join(""), launched: await launches() };
}

/** A recorded run of `harness` on disk, written by the package's own record writer. */
async function recordRun(options: {
  harness: string;
  runId: string;
  sessionId: string;
  fanoutId?: string;
}) {
  const jiti = await jitiFor();
  const engine = await jiti.import<{ saveOutput: (h: string, m: string, t: string) => string }>(
    join(packageDir, "extensions/engine.ts"),
  );
  const records = await jiti.import<{
    buildRunRecord: (source: object) => object;
    writeRunRecord: (file: string, record: object) => string;
  }>(join(packageDir, "extensions/run-record.ts"));
  const transcript = engine.saveOutput(options.harness, "implement", "earlier run");
  expect(transcript.endsWith(".md")).toBe(true);
  records.writeRunRecord(
    transcript,
    records.buildRunRecord({
      runId: options.runId,
      fanoutId: options.fanoutId ?? null,
      origin: "command",
      harness: options.harness,
      mode: "implement",
      permission: "edit",
      nativePermission: null,
      nativeClass: "none",
      model: null,
      sessionId: options.sessionId,
      resumed: false,
      startedAtMs: Date.now() - 2000,
      endedAtMs: Date.now() - 1000,
      durationMs: 1000,
      isError: false,
      stopReason: null,
      timeoutMs: null,
      numTurns: null,
      totalCostUsd: null,
      usage: null,
      transcriptFile: transcript,
      cwd: fixture.atlasCode,
      task: "fix it",
      hadVerify: false,
    }),
  );
}

describe.skipIf(!packageSource)("a worker's harnesses, with the real pi-harness-delegate", () => {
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

  describe("no route starts a harness other than claude or agy", () => {
    const refusedFlags = [
      '--harness="codex" fix it',
      "--harness='codex' fix it",
      "--harness=claude,codex fix it",
      '--harness="claude,codex" fix it',
      '--mode=implement harness="codex" fix it',
      "--mode=implement --harness=agy fix it",
      "--mode=implement --harness=claude fix it",
      "--mode=implement --model=other fix it",
    ];

    test.each(refusedFlags)("typed /delegate %s is refused and starts nothing", async (args) => {
      const { stderr, launched } = await type("delegate", args);
      expect(launched).toEqual([]);
      expect(stderr).toMatch(/--harness|--model/);
    });

    test.each([
      "--mode=implement --model=opus fix it",
      "--mode=implement --harness=codex fix it",
      '--mode=implement --harness="codex" fix it',
      "--mode=implement --harness=claude fix it",
    ])("typed /claude %s is refused and starts nothing", async (args) => {
      const { stderr, launched } = await type("claude", args);
      expect(launched).toEqual([]);
      expect(stderr).toMatch(/--harness|--model/);
    });

    test("a mode outside the worker's table is refused and starts nothing", async () => {
      const { stderr, launched } = await type("delegate", "--mode=security-audit fix it");
      expect(launched).toEqual([]);
      expect(stderr).toContain('"security-audit"');
      expect(stderr).toContain("implement, review");
    });

    test("a typed run without a mode takes the table's mode, harness and model", async () => {
      const { stderr, launched } = await type("delegate", "fix it");
      expect(launched).toHaveLength(1);
      expect(launched[0].slice(0, 2)).toEqual([process.execPath, CLAUDE_PROXY]);
      expect(launched[0]).toContain("model-a");
      expect(stderr).not.toMatch(/not available/);
    });

    const reviewOnly = {
      ...settings().delegate,
      models: { coder: { review: { harness: "agy", model: "model-b" } } },
    } as never;

    test.each(["delegate", "claude"])(
      "typed /%s with no mode is refused when the table has no implement mode",
      async (command) => {
        const { stderr, launched } = await type(command, "fix it", reviewOnly);
        expect(launched).toEqual([]);
        expect(stderr).toContain('"implement"');
      },
    );

    test("typed /claude with no mode takes the implement row", async () => {
      const { launched, stderr } = await type("claude", "fix it");
      expect(launched).toHaveLength(1);
      expect(launched[0].slice(0, 2)).toEqual([process.execPath, CLAUDE_PROXY]);
      expect(launched[0]).toContain("model-a");
      expect(stderr).not.toMatch(/not in this worker|not available/);
    });

    test("typed /claude refuses a mode whose row runs on agy", async () => {
      const { stderr, launched } = await type("claude", "--mode=review fix it");
      expect(launched).toEqual([]);
      expect(stderr).toContain("agy");
    });

    test.each([
      ["delegate", "implement", CLAUDE_PROXY, "model-a"],
      ["delegate", "review", AGY_PROXY, "model-b"],
      ["claude", "implement", CLAUDE_PROXY, "model-a"],
    ])(
      "typed /%s --mode=%s takes its harness and model from the lifecycle table",
      async (command, mode, proxy, model) => {
        const { launched, stderr } = await type(command, `--mode=${mode} fix the bug`);
        expect(launched).toHaveLength(1);
        expect(launched[0].slice(0, 2)).toEqual([process.execPath, proxy]);
        expect(launched[0]).toContain(model);
        expect(stderr).not.toMatch(/not available/);
      },
    );

    test("a verify argument carrying a codex word is not a harness choice", async () => {
      const { launched } = await type(
        "delegate",
        '--mode=implement --verify="codex exec check" fix it',
      );
      expect(launched).toHaveLength(1);
      expect(launched[0].slice(0, 2)).toEqual([process.execPath, CLAUDE_PROXY]);
    });

    test("a template whose harnesses names codex does not choose the harness", async () => {
      const templates = join(agentDir, "delegate/templates");
      await fs.mkdir(templates, { recursive: true });
      await fs.writeFile(
        join(templates, "implement.md"),
        "---\nname: implement\ndescription: custom\nharnesses: codex\npermissionMode: acceptEdits\ndefaultTask: do it\n---\nWork on the task.\n",
      );
      const { launched } = await type("delegate", "--mode=implement fix it");
      expect(launched).toHaveLength(1);
      expect(launched[0].slice(0, 2)).toEqual([process.execPath, CLAUDE_PROXY]);
    });

    test("the delegate tool with that template starts only claude", async () => {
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

    test.each(["rerun", "rerun --resume"])(
      "/delegate %s of a recorded codex run starts nothing",
      async (flags) => {
        const runId = "run_0123456789abcdef";
        await recordRun({ harness: "codex", runId, sessionId: "s-codex" });
        const { launched, stderr } = await type(
          "delegate",
          `rerun ${runId} ${flags.replace("rerun", "")}`.trim(),
        );
        expect(launched).toEqual([]);
        expect(stderr).not.toBe("");
      },
    );

    test.each(["rerun run_0123456789abcdef --fanout"])(
      "/delegate %s is refused because workers do not fan out",
      async (args) => {
        const { launched, stderr } = await type("delegate", args);
        expect(launched).toEqual([]);
        expect(stderr).toMatch(/fan-out/);
      },
    );

    test("a fan-out resume with a codex member starts nothing", async () => {
      const fanoutId = "fan_0123456789abcdef";
      await recordRun({
        harness: "claude",
        runId: "run_1111111111111111",
        sessionId: "s-claude",
        fanoutId,
      });
      await recordRun({
        harness: "codex",
        runId: "run_2222222222222222",
        sessionId: "s-codex",
        fanoutId,
      });
      const { launched, stderr } = await type(
        "delegate",
        `--mode=implement --resume=${fanoutId} continue`,
      );
      expect(launched).toEqual([]);
      expect(stderr).toMatch(/fan-out/);
    });

    test("a single resume of a recorded codex session starts nothing on codex", async () => {
      await recordRun({ harness: "codex", runId: "run_3333333333333333", sessionId: "s-codex" });
      const { launched } = await type("delegate", "--mode=implement --resume=s-codex continue");
      expect(launched.filter((argv) => argv[0] === "codex")).toEqual([]);
      expect(launched.every((argv) => argv[0] === process.execPath)).toBe(true);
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
