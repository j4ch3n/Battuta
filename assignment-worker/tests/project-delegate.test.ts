import { promises as fs } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { connectChannel, type WorkerMessage } from "../delegate-channel.ts";
import { sessionRecords } from "../delegate-runs.ts";
import { registerProjectDelegate, routeThroughLauncher } from "../project-delegate.ts";
import type { WorkerType } from "../contracts.ts";
import { settings } from "./fixtures.ts";
import { createProjectsFixture, type ProjectsFixture } from "./project-fixture.ts";

// Runs report a made-up process group; never signal a real one from a unit test.
vi.mock("../process-group.ts", () => ({
  signalGroup: vi.fn(() => false),
  groupAlive: vi.fn(() => false),
  waitGroupGone: vi.fn(() => Promise.resolve(true)),
}));

// A package-local stand-in for pi-harness-delegate's entry point: it is TypeScript with a runtime import of a
// pi peer (as the real package has), registers the tools the real one does, and reports what each run tool
// receives: its cwd and parameters, the claude harness command it would start, and the delegate environment.
// A run settles at once unless a test holds it through \`globalThis.fakeDelegate\`.
const FAKE_REGISTRY = `
export const HARNESSES = {
  claude: { binary: "claude", buildArgs: (o: { prompt: string }) => ["-p", o.prompt] },
  codex: { binary: "codex", buildArgs: () => ["exec"] },
  opencode: { binary: "opencode", buildArgs: () => ["run"] },
  amp: { binary: "amp", buildArgs: () => ["-x"] },
  devin: {
    binary: "devin",
    buildArgs: () => ["acp"],
    parseLine: () => ({}),
    extractResult: () => null,
  },
};
export const ALIASES: Record<string, string> = { omp: "amp" };
export const getHarness = (name: string) => (HARNESSES as Record<string, unknown>)[ALIASES[name] ?? name];
`;
const FAKE_PACKAGE = `
import { visibleWidth } from "@earendil-works/pi-tui";
import { ALIASES, getHarness, HARNESSES } from "./harnesses/registry.ts";
export default function (pi: any) {
  for (const name of ["delegate", "claude_delegate", "delegate_modes"])
    pi.registerTool({
      name,
      label: name,
      description: name + " tool.",
      parameters: { type: "object", properties: { task: { type: "string" }, ...(name === "delegate" && { harness: { type: "string" }, model: { type: "string" }, maxBudgetUsd: { type: "number" } }) }, required: ["task"] },
      execute: (_id: string, params: object, signal: AbortSignal, onUpdate: any, ctx: any) => {
        const harness = getHarness((params as any).harness ?? "claude") as any;
        const env = Object.fromEntries(
          Object.entries(process.env).filter(([key]) => key.startsWith("BATTUTA_DELEGATE_")),
        );
        const details = {
          cwd: ctx.cwd,
          // The package's delegate_modes report shape: every registry harness (or the filtered one) and the package's own modes.
          harnesses: Object.keys(HARNESSES)
            .filter((key) => !(params as any).harness || key === (ALIASES[(params as any).harness] ?? (params as any).harness))
            .map((key) => ({ name: key, onPath: true })),
          modes: ["implement", "review", "plan", "docs"].map((mode) => ({ name: mode, description: mode + " mode" })),
          params,
          hasUI: ctx.hasUI,
          trusted: ctx.isProjectTrusted(),
          peerWidth: visibleWidth("abc"),
          command: [harness.binary, ...harness.buildArgs({ prompt: "p", model: (params as any).model })],
          acpCommand: [harness.binary, ...(harness.buildAcpArgs ?? harness.buildArgs)({ prompt: "p", model: (params as any).model })],
          env,
        };
        const result = { content: [{ type: "text", text: "package report" }], details };
        const control = (globalThis as any).fakeDelegate;
        if (!control?.hold || name === "delegate_modes") return Promise.resolve(result);
        return new Promise((resolve, reject) => {
          control.runs.push({ resolve: () => resolve(result), reject, signal, onUpdate, details });
          signal?.addEventListener("abort", () => reject(new Error("cancelled")));
        });
      },
    });
  pi.registerCommand("delegate", {
    description: "status",
    handler: async (args: string) => {
      ((globalThis as any).packageCommandArgs ??= []).push(args);
    },
  });
}
`;

type HeldRun = {
  resolve(): void;
  reject(error: Error): void;
  signal: AbortSignal;
  onUpdate?: (partial: unknown) => void;
  details: { env: Record<string, string> };
};
const held = () =>
  (globalThis as unknown as { fakeDelegate: { runs: HeldRun[] } }).fakeDelegate.runs;
function hold() {
  (globalThis as unknown as { fakeDelegate: unknown }).fakeDelegate = { hold: true, runs: [] };
}

let fixture: ProjectsFixture;
let profileDir: string;
const cleanups: (() => Promise<void> | void)[] = [];
beforeEach(async () => {
  fixture = await createProjectsFixture();
  profileDir = join(fixture.home, "profile");
  const dir = join(profileDir, "npm/node_modules/pi-harness-delegate/extensions");
  await fs.mkdir(join(dir, "harnesses"), { recursive: true });
  await fs.writeFile(join(dir, "index.ts"), FAKE_PACKAGE);
  await fs.writeFile(join(dir, "harnesses", "registry.ts"), FAKE_REGISTRY);
});
afterEach(async () => {
  for (const cleanup of cleanups.splice(0)) await cleanup();
  delete (globalThis as unknown as { fakeDelegate?: unknown }).fakeDelegate;
  vi.useRealTimers();
  await fixture.dispose();
});

type Registered = {
  description: string;
  parameters: { properties: Record<string, unknown>; required: string[] };
  execute: (...args: unknown[]) => Promise<{
    content: { type: string; text: string }[];
    details: {
      cwd: string;
      harnesses: { name: string }[];
      modes: { name: string; harness: string; model: string }[];
      params: object;
      hasUI: boolean;
      trusted: boolean;
      peerWidth?: number;
      command: string[];
      acpCommand?: string[];
      env: Record<string, string>;
    };
  }>;
};

// A test-local table: the behaviour is the lookup, not the configured models.
const TABLE = {
  ...settings().delegate,
  effort: { easy: "low", medium: "medium", hard: "high", hail_mary: "xhigh" },
  models: {
    coder: {
      implement: { harness: "claude", model: "model-a" },
      review: { harness: "agy", model: "model-b" },
    },
  },
} as const;

type Limits = { maxRuns: number; inactivityMs: number } | undefined;
async function install(
  log = vi.fn(),
  paths: { proxyPath?: string; agyProxyPath?: string; launcherPath?: string } = {},
  limits: () => Limits = () => ({ maxRuns: 3, inactivityMs: 300_000 }),
  workerType: WorkerType = "coder",
  table: typeof TABLE = TABLE,
) {
  const tools = new Map<string, Registered>();
  const commands: string[] = [];
  const commandHandlers = new Map<string, (args: string, ctx: unknown) => Promise<void>>();
  const handlers = new Map<string, ((event: unknown, ctx: unknown) => unknown)[]>();
  const sendMessage = vi.fn();
  const appendEntry = vi.fn();
  const pi = {
    registerTool: (tool: { name: string } & Registered) => tools.set(tool.name, tool),
    registerCommand: (
      name: string,
      options: { handler: (args: string, ctx: unknown) => Promise<void> },
    ) => {
      commands.push(name);
      commandHandlers.set(name, options.handler);
    },
    on: (event: string, handler: (event: unknown, ctx: unknown) => unknown) =>
      handlers.set(event, [...(handlers.get(event) ?? []), handler]),
    sendMessage,
    appendEntry,
  } as unknown as ExtensionAPI;
  const handle = await registerProjectDelegate(pi, {
    profileDir,
    projectsRoot: fixture.projectsRoot,
    log,
    limits,
    delegate: () => ({ settings: table, workerType }),
    ...paths,
  });
  const emit = async (event: string, ctx: unknown = session("atlas"), data: object = {}) => {
    for (const handler of handlers.get(event) ?? []) await handler({ type: event, ...data }, ctx);
  };
  await emit("session_start", session("atlas"), { reason: "startup" });
  cleanups.push(() => emit("session_shutdown"));
  return { tools, commands, commandHandlers, log, sendMessage, appendEntry, handle, emit };
}

function session(project?: string, entries: object[] = []) {
  return {
    cwd: "/worker/bot",
    hasUI: true,
    isProjectTrusted: () => true,
    sessionManager: {
      getSessionFile: () => "/sessions/one.jsonl",
      getEntries: () => [
        ...(project
          ? [
              {
                type: "custom",
                customType: "assignment-binding",
                data: {
                  project,
                  assignment_id: "0123abcd",
                  claimed_at: "2026-11-19T10:00:00Z",
                  difficulty: "hard",
                },
              },
            ]
          : []),
        ...entries,
      ],
    },
  } as unknown as ExtensionContext;
}

/** A call in the implement mode unless the params name another. */
const run = (tool: Registered | undefined, params: object, ctx: ExtensionContext) =>
  tool!.execute("id", { mode: "implement", ...params }, undefined, vi.fn(), ctx);
/** What the package receives for the implement mode, whose table row is claude. */
const IMPLEMENT = { mode: "implement", ...TABLE.models.coder.implement };
const REVIEW = { mode: "review", ...TABLE.models.coder.review };

/** Plays the launcher and proxy of the held run: reports its group, then announces the session. */
async function proxyFor(run: HeldRun, sessionId = "s-1") {
  const launcher = await connectChannel(
    run.details.env.BATTUTA_DELEGATE_SOCKET,
    run.details.env.BATTUTA_DELEGATE_TOKEN,
    "launcher",
  );
  launcher.send({ type: "launched", pgid: 4242 });
  launcher.close();
  const client = await connectChannel(
    run.details.env.BATTUTA_DELEGATE_SOCKET,
    run.details.env.BATTUTA_DELEGATE_TOKEN,
  );
  const received: WorkerMessage[] = [];
  client.onMessage((message) => received.push(message));
  client.send({ type: "started", sessionId });
  cleanups.push(() => client.close());
  return { client, received };
}

/** Starts a held delegate run and plays its proxy until the tool call returns. */
async function startHeld(tools: Map<string, Registered>, params: object = { task: "x" }) {
  hold();
  const call = run(tools.get("delegate"), params, session("atlas"));
  await vi.waitFor(() => expect(held()).toHaveLength(1));
  const proxy = await proxyFor(held()[0]);
  return { result: await call, heldRun: held()[0], ...proxy };
}

test("delegate runs in the bound project's code folder, not the worker's cwd", async () => {
  const { tools } = await install();
  const { details } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
  expect(details.cwd).toBe(join(fixture.projectsRoot, "atlas", "code"));
  expect(details.params).toEqual({ task: "x", ...IMPLEMENT });
});

test("a worker registers no claude_delegate, which would bypass the table's harness", async () => {
  const { tools } = await install();
  expect(tools.has("claude_delegate")).toBe(false);
});

test("a cwd from the brief replaces the code folder and is not passed on to the package", async () => {
  const { tools } = await install();
  const { details } = await run(
    tools.get("delegate"),
    { task: "x", cwd: fixture.atlasWorktree },
    session("atlas"),
  );
  expect(details.cwd).toBe(fixture.atlasWorktree);
  expect(details.params).toEqual({ task: "x", ...IMPLEMENT });
});

test("an existing folder outside the project is accepted as cwd and reaches the package", async () => {
  const external = join(fixture.home, "client-repo");
  await fs.mkdir(external);
  const { tools } = await install();
  const { details } = await run(
    tools.get("delegate"),
    { task: "x", cwd: external },
    session("atlas"),
  );
  expect(details.cwd).toBe(await fs.realpath(external));
  expect(details.params).toEqual({ task: "x", ...IMPLEMENT });
});

test.each([
  ["a relative path", () => "relative/folder"],
  ["a folder that does not exist", () => join(fixture.home, "missing")],
  ["a file", () => join(fixture.home, "note.txt")],
])("a cwd that is %s is refused and the package is never run", async (_label, makeCwd) => {
  await fs.writeFile(join(fixture.home, "note.txt"), "x");
  const cwd = makeCwd();
  const { tools } = await install();
  hold();
  await expect(run(tools.get("delegate"), { task: "x", cwd }, session("atlas"))).rejects.toThrow(
    "Delegation cannot start",
  );
  expect(held()).toHaveLength(0);
});

test("a session that is not bound to an assignment cannot delegate", async () => {
  const { tools } = await install();
  await expect(run(tools.get("delegate"), { task: "x" }, session())).rejects.toThrow(
    "not bound to an assignment",
  );
});

test("an unregistered project cannot delegate", async () => {
  const { tools } = await install();
  await expect(run(tools.get("delegate"), { task: "x" }, session("nosuch"))).rejects.toThrow(
    'project "nosuch" has no registered folder',
  );
});

test("the run tool schema requires a mode, gains an optional cwd and addDirs and keeps the package's task", async () => {
  const { tools } = await install();
  const { parameters, description } = tools.get("delegate")!;
  expect(Object.keys(parameters.properties)).toEqual(["task", "mode", "cwd", "addDirs"]);
  expect(parameters.required).toEqual(["task", "mode"]);
  expect(description).toContain("delegate tool.");
});

test.each([
  ["harness", { harness: "claude" }],
  ["model", { model: "x" }],
  ["harness and model", { harness: "claude", model: "x" }],
] as const)("a call passing %s is refused and no run starts", async (_name, extra) => {
  const { tools } = await install();
  hold();
  await expect(
    run(tools.get("delegate"), { task: "x", mode: "review", ...extra }, session("atlas")),
  ).rejects.toThrow("Delegation cannot start");
  expect(held()).toHaveLength(0);
});

test.each([
  ["a mode the worker type has no row for", "research", undefined],
  ["a worker type without rows", "implement", "influencer"],
] as const)("%s is refused before the package runs", async (_name, mode, workerType) => {
  const { tools } = await install(vi.fn(), {}, undefined, workerType);
  hold();
  await expect(run(tools.get("delegate"), { task: "x", mode }, session("atlas"))).rejects.toThrow(
    "Delegation cannot start",
  );
  expect(held()).toHaveLength(0);
});

test("tools that start no run and the package's commands are registered untouched", async () => {
  const { tools, commands } = await install();
  const modes = tools.get("delegate_modes")!;
  expect(Object.keys(modes.parameters.properties)).toEqual(["task"]);
  expect((await run(modes, {}, session())).details.cwd).toBe("/worker/bot");
  expect(commands).toEqual(["delegate"]);
});

describe("the /delegate command", () => {
  const typed = async (args: string) => {
    const seen = globalThis as unknown as { packageCommandArgs?: string[] };
    seen.packageCommandArgs = [];
    const notify = vi.fn();
    const { commandHandlers } = await install();
    await commandHandlers.get("delegate")!(args, {
      ...session("atlas"),
      hasUI: true,
      ui: { notify },
    });
    return { reached: seen.packageCommandArgs, notify };
  };

  test.each([
    "codex review fix it",
    "CODEX review fix it",
    "--harness=codex fix it",
    "--harness=claude,opencode fix it",
    "harness=amp fix it",
    "omp fix it",
    "devin fix it",
    "all fix it",
    "list codex",
    "history --harness=devin",
    "--budget=1 codex fix it",
    "--harness=agy --mode=implement fix it",
    "--model=other --mode=implement fix it",
    "--mode=security-audit fix it",
  ])("refuses %j before the package sees it", async (args) => {
    const { reached, notify } = await typed(args);
    expect(reached).toEqual([]);
    expect(notify).toHaveBeenCalledWith(expect.any(String), "warning");
  });

  test.each(["list claude", "history", ""])(
    "passes the subcommand %j to the package unchanged",
    async (args) => {
      const { reached, notify } = await typed(args);
      expect(reached).toEqual([args]);
      expect(notify).not.toHaveBeenCalled();
    },
  );

  test.each([
    ["--mode=implement fix the codex parser", "--harness=claude --model=model-a"],
    ["--mode=review fix it", "--harness=agy --model=model-b"],
  ])("gives %j its table row's harness and model", async (args, row) => {
    const { reached, notify } = await typed(args);
    expect(reached).toEqual([`${row} ${args}`]);
    expect(notify).not.toHaveBeenCalled();
  });

  test("takes the table's mode, harness and model for a run that names no mode", async () => {
    const { reached, notify } = await typed("fix it");
    expect(reached).toEqual(["--harness=claude --model=model-a --mode=implement fix it"]);
    expect(notify).not.toHaveBeenCalled();
  });
});

test("the package's runtime peer imports resolve to pi's own copies, so its tools run", async () => {
  const { tools } = await install();
  const { details } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
  expect(details.peerWidth).toBe(3);
});

test("a missing package logs at error level, names the path and registers nothing", async () => {
  await fs.rm(join(profileDir, "npm"), { recursive: true });
  const log = vi.fn();
  const { tools, commands } = await install(log);
  expect(tools.size).toBe(0);
  expect(commands).toEqual([]);
  expect(log).toHaveBeenCalledTimes(1);
  expect(log.mock.calls[0][0]).toContain(
    join(profileDir, "npm/node_modules/pi-harness-delegate/extensions/index.ts"),
  );
  expect(log.mock.calls[0][0]).toContain("NOT registered");
});

test("a present package logs nothing", async () => {
  const { log } = await install();
  expect(log).not.toHaveBeenCalled();
});

test("a missing jiti logs at error level and registers nothing, so the rest of the extension still loads", async () => {
  vi.resetModules();
  // jiti is unavailable: loading it fails before any package file is read.
  vi.doMock("jiti", () => ({
    createJiti: () => {
      throw new Error("jiti is unavailable");
    },
  }));
  try {
    const { registerProjectDelegate: loadDelegate } = await import("../project-delegate.ts");
    const tools = new Map<string, unknown>();
    const commands: string[] = [];
    const log = vi.fn();
    const pi = {
      registerTool: (tool: { name: string }) => tools.set(tool.name, tool),
      registerCommand: (name: string) => commands.push(name),
    } as unknown as ExtensionAPI;
    await expect(
      loadDelegate(pi, {
        profileDir,
        projectsRoot: fixture.projectsRoot,
        log,
        limits: () => undefined,
        delegate: () => undefined,
      }),
    ).resolves.toBeUndefined();
    expect(tools.size).toBe(0);
    expect(commands).toEqual([]);
    expect(log).toHaveBeenCalledTimes(1);
    expect(log.mock.calls[0][0]).toContain("jiti is unavailable");
    expect(log.mock.calls[0][0]).toContain("NOT registered");
  } finally {
    vi.doUnmock("jiti");
    vi.resetModules();
  }
});

test("delegate returns once the run has started, before it finishes", async () => {
  const { tools, sendMessage } = await install();
  const { result, heldRun } = await startHeld(tools);
  expect(result.content[0].text).toContain("session s-1");
  expect(sendMessage).not.toHaveBeenCalled();
  heldRun.resolve();
});

test("a run that settles before it starts returns the package's result directly", async () => {
  const { tools, sendMessage } = await install();
  const { content } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
  expect(content[0].text).toBe("package report");
  expect(sendMessage).not.toHaveBeenCalled();
});

test("a delegate beyond delegate.max_runs is refused", async () => {
  const { tools } = await install(vi.fn(), {}, () => ({ maxRuns: 1, inactivityMs: 300_000 }));
  const { heldRun } = await startHeld(tools);
  await expect(run(tools.get("delegate"), { task: "y" }, session("atlas"))).rejects.toThrow(
    "delegate.max_runs",
  );
  heldRun.resolve();
});

test("a fan-out resume is refused before the package runs", async () => {
  const { tools } = await install();
  hold();
  await expect(
    run(tools.get("delegate"), { task: "x", resumeFanout: "fan_1" }, session("atlas")),
  ).rejects.toThrow("fan-out");
  expect(held()).toHaveLength(0);
});

test("missing lifecycle settings leave delegation unavailable and log an error", async () => {
  const log = vi.fn();
  const { tools } = await install(log, {}, () => undefined);
  expect(log).toHaveBeenCalledWith(expect.stringContaining("NOT available"));
  await expect(run(tools.get("delegate"), { task: "x" }, session("atlas"))).rejects.toThrow(
    "Delegation cannot start",
  );
});

test("delegate_reply, delegate_status and delegate_stop take an optional runId", async () => {
  const { tools } = await install();
  for (const name of ["delegate_reply", "delegate_status", "delegate_stop"])
    expect(tools.get(name)!.parameters.properties).toHaveProperty("runId");
});

test("a stalled run resumes its session with the package tool, in the same folder and with the brief's other parameters", async () => {
  const { tools } = await install(vi.fn(), {}, () => ({ maxRuns: 3, inactivityMs: 300 }));
  const { heldRun, received } = await startHeld(tools, {
    task: "x",
    mode: "review",
    cwd: fixture.atlasWorktree,
  });
  await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
  heldRun.reject(new Error("interrupted"));
  await vi.waitFor(() => expect(held()).toHaveLength(2));
  const resumed = held()[1].details as unknown as { cwd: string; params: Record<string, unknown> };
  expect(resumed.cwd).toBe(fixture.atlasWorktree);
  expect(resumed.params).toMatchObject({ ...REVIEW, sessionId: "s-1" });
  expect(resumed.params.task).not.toBe("x");
  expect(resumed.params).not.toHaveProperty("cwd");
  await proxyFor(held()[1]);
  held()[1].resolve();
});

test("completion is sent as a turn-starting delegate-run message with the package's text", async () => {
  const { tools, sendMessage, handle } = await install();
  const { heldRun } = await startHeld(tools);
  expect(handle?.isRunActive()).toBe(true);
  heldRun.resolve();
  await vi.waitFor(() => expect(sendMessage).toHaveBeenCalled());
  expect(sendMessage).toHaveBeenCalledWith(
    expect.objectContaining({
      customType: "delegate-run",
      content: expect.stringContaining("package report") as string,
    }),
    { triggerTurn: true },
  );
  expect(handle?.isRunActive()).toBe(false);
});

test("a failed run is sent as a turn-starting message with the error", async () => {
  const { tools, sendMessage } = await install();
  const { heldRun } = await startHeld(tools);
  heldRun.reject(new Error("claude exited with code 1"));
  await vi.waitFor(() => expect(sendMessage).toHaveBeenCalled());
  expect(sendMessage).toHaveBeenCalledWith(
    expect.objectContaining({
      content: expect.stringContaining("claude exited with code 1") as string,
    }),
    { triggerTurn: true },
  );
});

const paths = {
  proxyPath: "/opt/proxy.js",
  agyProxyPath: "/opt/agy-proxy.js",
  launcherPath: "/opt/launcher.js",
};
test("claude runs through the launcher and its proxy", async () => {
  const { tools } = await install(vi.fn(), paths);
  const { details } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
  expect(details.command).toEqual([
    process.execPath,
    "/opt/launcher.js",
    process.execPath,
    "/opt/proxy.js",
    "-p",
    "p",
  ]);
});

test("agy runs through the launcher and its proxy", async () => {
  const { tools } = await install(vi.fn(), paths);
  const { details } = await run(
    tools.get("delegate"),
    { task: "x", mode: "review" },
    session("atlas"),
  );
  expect(details.acpCommand).toEqual([
    process.execPath,
    "/opt/launcher.js",
    process.execPath,
    "/opt/agy-proxy.js",
    "acp",
    "--model",
    "model-b",
  ]);
});

test("a harness without a proxy keeps its own binary", () => {
  const agy = { binary: "agy", buildArgs: (_opts: unknown) => ["acp"] };
  routeThroughLauncher({ agy }, { launcher: "/opt/launcher.js", proxies: { claude: "/opt/p.js" } });
  expect([agy.binary, ...agy.buildArgs({})]).toEqual([
    process.execPath,
    "/opt/launcher.js",
    "agy",
    "acp",
  ]);
});

test("a package without devin logs an error and registers no delegation", async () => {
  await fs.writeFile(
    join(profileDir, "npm/node_modules/pi-harness-delegate/extensions/harnesses/registry.ts"),
    FAKE_REGISTRY.replace("devin:", "notDevin:"),
  );
  const log = vi.fn();
  const { tools } = await install(log, paths);
  expect(log).toHaveBeenCalledWith(expect.stringContaining("agy"));
  expect(tools.has("delegate")).toBe(false);
  expect(tools.has("delegate_modes")).toBe(false);
});

test("routing twice does not wrap twice", async () => {
  await install(vi.fn(), paths);
  const { tools } = await install(vi.fn(), paths);
  const { details } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
  expect(details.command).toEqual([
    process.execPath,
    "/opt/launcher.js",
    process.execPath,
    "/opt/proxy.js",
    "-p",
    "p",
  ]);
});

test("the run context has hasUI false", async () => {
  const { tools } = await install();
  const { details } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
  expect(details.hasUI).toBe(false);
});

test.each(["the code folder", "an explicit cwd"])(
  "a trusted worker session does not make %s trusted, so its own run templates never load",
  async (folder) => {
    const { tools } = await install();
    const cwd = folder === "an explicit cwd" ? { cwd: fixture.atlasWorktree } : {};
    const { details } = await run(tools.get("delegate"), { task: "x", ...cwd }, session("atlas"));
    expect(details.trusted).toBe(false);
  },
);

test("the socket, token, pre-approved directories and effort are set for the run and cleared after it", async () => {
  const { tools } = await install();
  const { heldRun } = await startHeld(tools);
  const env = heldRun.details.env;
  expect(env.BATTUTA_DELEGATE_SOCKET).toMatch(/battuta-delegate-\d+-[0-9a-f]{12}\.sock$/);
  expect(env.BATTUTA_DELEGATE_TOKEN).toMatch(/^[0-9a-f]{32}$/);
  expect(JSON.parse(env.BATTUTA_DELEGATE_DIRS)).toEqual(
    expect.arrayContaining([fixture.atlasWork]),
  );
  // The bound assignment is hard.
  expect(env.BATTUTA_DELEGATE_EFFORT).toBe(TABLE.effort.hard);
  heldRun.resolve();
  await vi.waitFor(() => expect(process.env.BATTUTA_DELEGATE_TOKEN).toBeUndefined());
  expect(process.env.BATTUTA_DELEGATE_SOCKET).toBeUndefined();
  expect(process.env.BATTUTA_DELEGATE_DIRS).toBeUndefined();
  expect(process.env.BATTUTA_DELEGATE_EFFORT).toBeUndefined();
});

test("delegate_reply with requestId sends an answer; without it sends guidance", async () => {
  const { tools } = await install();
  const { client, received, heldRun } = await startHeld(tools);
  client.send({
    type: "request",
    id: "r-1",
    kind: "question",
    questions: [{ question: "Which?" }],
  });
  const reply = tools.get("delegate_reply")!;
  await vi.waitFor(() =>
    expect(
      reply.execute(
        "id",
        { requestId: "r-1", text: "this one" },
        undefined,
        vi.fn(),
        session("atlas"),
      ),
    ).resolves.toBeDefined(),
  );
  await reply.execute("id", { text: "also check the docs" }, undefined, vi.fn(), session("atlas"));
  await vi.waitFor(() => expect(received).toHaveLength(2));
  expect(received).toEqual([
    { type: "answer", id: "r-1", allow: true, text: "this one" },
    { type: "guide", text: "also check the docs" },
  ]);
  heldRun.resolve();
});

test("delegate_reply to an unknown request is refused", async () => {
  const { tools } = await install();
  const { heldRun } = await startHeld(tools);
  await expect(
    tools
      .get("delegate_reply")!
      .execute("id", { requestId: "nope", text: "x" }, undefined, vi.fn(), session("atlas")),
  ).rejects.toThrow("no pending request nope");
  heldRun.resolve();
});

test("delegate_reply after the input closed returns the run-finished text", async () => {
  const { tools } = await install();
  const { client, heldRun } = await startHeld(tools);
  client.send({ type: "closed" });
  const reply = tools.get("delegate_reply")!;
  await vi.waitFor(() =>
    expect(
      reply.execute("id", { text: "more" }, undefined, vi.fn(), session("atlas")),
    ).rejects.toThrow("run finished; start a new run with sessionId to continue"),
  );
  heldRun.resolve();
});

test("a request starts a turn and expired is shown without starting one", async () => {
  const { tools, sendMessage } = await install();
  const { client, heldRun } = await startHeld(tools);
  client.send({
    type: "request",
    id: "r-1",
    kind: "permission",
    tool: "Bash",
    input: { command: "npm i" },
    path: "/opt",
  });
  await vi.waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(1));
  expect(sendMessage.mock.calls[0][0]).toMatchObject({ customType: "delegate-request" });
  expect((sendMessage.mock.calls[0][0] as { content: string }).content).toContain("r-1");
  expect(sendMessage.mock.calls[0][1]).toEqual({ triggerTurn: true });
  client.send({ type: "expired", id: "r-1" });
  await vi.waitFor(() => expect(sendMessage).toHaveBeenCalledTimes(2));
  expect(sendMessage.mock.calls[1][1]).toEqual({ triggerTurn: false });
  heldRun.resolve();
});

test("delegate_status reports progress, pending requests and the session id", async () => {
  const { tools } = await install();
  const { client, heldRun } = await startHeld(tools);
  heldRun.onUpdate?.({ content: [{ type: "text", text: "editing index.html" }] });
  client.send({ type: "request", id: "r-7", kind: "question", questions: [] });
  const status = tools.get("delegate_status")!;
  await vi.waitFor(async () => {
    const { content } = await status.execute("id", {}, undefined, vi.fn(), session("atlas"));
    expect(content[0].text).toContain("r-7");
  });
  const { content } = await status.execute("id", {}, undefined, vi.fn(), session("atlas"));
  expect(content[0].text).toContain("editing index.html");
  expect(content[0].text).toContain("s-1");
  heldRun.resolve();
});

test("delegate_stop sends stop and aborts the run if it has not settled within 10 s", async () => {
  const { tools } = await install();
  const { received, heldRun } = await startHeld(tools);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const stopping = tools
    .get("delegate_stop")!
    .execute("id", {}, undefined, vi.fn(), session("atlas"));
  await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
  expect(heldRun.signal.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(10_000);
  await stopping;
  expect(heldRun.signal.aborted).toBe(true);
});

test("the background run uses its own abort signal, not the tool call's", async () => {
  const { tools } = await install();
  hold();
  const controller = new AbortController();
  const call = tools
    .get("delegate")!
    .execute("id", { task: "x", mode: "implement" }, controller.signal, vi.fn(), session("atlas"));
  await vi.waitFor(() => expect(held()).toHaveLength(1));
  await proxyFor(held()[0]);
  await call;
  controller.abort();
  expect(held()[0].signal.aborted).toBe(false);
  held()[0].resolve();
});

test("delegate, delegate_reply, delegate_status and delegate_stop are registered", async () => {
  const { tools } = await install();
  expect([...tools.keys()]).toEqual(
    expect.arrayContaining(["delegate", "delegate_reply", "delegate_status", "delegate_stop"]),
  );
});

const record = (data: object) => ({
  type: "custom",
  customType: "delegate-run",
  data: { harness: "claude", ...data },
});
const running = (cwd: string) => ({ assignment_id: "0123abcd", cwd, state: "running" });

describe("session records", () => {
  test("sessionRecords keeps the last state of each recorded session", () => {
    const records = sessionRecords(
      session("atlas", [
        record({ sessionId: "s-1", ...running("/a"), harness: "claude" }),
        record({ sessionId: "s-1", state: "finished" }),
        record({ sessionId: "s-2", ...running("/b"), harness: "agy" }),
      ]),
    );
    expect(records.get("s-1")).toEqual({ ...running("/a"), harness: "claude", state: "finished" });
    expect(records.get("s-2")).toEqual({ ...running("/b"), harness: "agy" });
  });

  test("a sessionId recorded for this assignment resumes in its recorded cwd", async () => {
    const { tools } = await install();
    const ctx = session("atlas", [
      record({
        sessionId: "s-old",
        assignment_id: "0123abcd",
        cwd: fixture.atlasWorktree,
        state: "running",
      }),
      record({ sessionId: "s-old", state: "finished" }),
    ]);
    const { details } = await run(
      tools.get("delegate"),
      { task: "continue", sessionId: "s-old" },
      ctx,
    );
    expect(details.cwd).toBe(fixture.atlasWorktree);
    expect(details.params).toEqual({ task: "continue", sessionId: "s-old", ...IMPLEMENT });
  });

  test("a resumed session keeps its harness", async () => {
    const { tools } = await install();
    const ctx = session("atlas", [
      record({ sessionId: "s-agy", ...running(fixture.atlasCode), harness: "agy" }),
    ]);
    hold();
    await expect(
      run(tools.get("delegate"), { task: "x", mode: "implement", sessionId: "s-agy" }, ctx),
    ).rejects.toThrow(/Delegation cannot start: session .* ran on agy/);
    expect(held()).toHaveLength(0);
  });

  test("a sessionId from another assignment is refused with the fixed text", async () => {
    const { tools } = await install();
    const ctx = session("atlas", [
      record({
        sessionId: "s-other",
        assignment_id: "89abcdef",
        cwd: fixture.atlasCode,
        state: "finished",
      }),
    ]);
    await expect(
      run(tools.get("delegate"), { task: "x", sessionId: "s-other" }, ctx),
    ).rejects.toThrow("session belongs to another assignment");
  });

  test("an unknown sessionId is refused", async () => {
    const { tools } = await install();
    await expect(
      run(tools.get("delegate"), { task: "x", sessionId: "s-unknown" }, session("atlas")),
    ).rejects.toThrow("session s-unknown was not started for this assignment");
  });

  test("a resume that asks for a different cwd is refused", async () => {
    const { tools } = await install();
    const ctx = session("atlas", [
      record({
        sessionId: "s-old",
        assignment_id: "0123abcd",
        cwd: fixture.atlasWorktree,
        state: "finished",
      }),
    ]);
    await expect(
      run(tools.get("delegate"), { task: "x", sessionId: "s-old", cwd: fixture.atlasWork }, ctx),
    ).rejects.toThrow("a resumed run stays in its original folder");
  });

  test("a run without sessionId never passes sessionId to the package", async () => {
    const { tools } = await install();
    const { details } = await run(tools.get("delegate"), { task: "x" }, session("atlas"));
    expect(details.params).not.toHaveProperty("sessionId");
  });

  test("on session_start a running record without finished sends the interrupted notice without starting a turn", async () => {
    const { sendMessage, emit } = await install();
    await emit(
      "session_start",
      session("atlas", [
        record({
          sessionId: "s-cut",
          assignment_id: "0123abcd",
          cwd: fixture.atlasCode,
          state: "running",
        }),
      ]),
      { reason: "startup" },
    );
    expect(sendMessage).toHaveBeenCalledTimes(1);
    expect(sendMessage.mock.calls[0][0]).toMatchObject({ customType: "delegate-run" });
    expect((sendMessage.mock.calls[0][0] as { content: string }).content).toContain("s-cut");
    expect(sendMessage.mock.calls[0][1]).toEqual({ triggerTurn: false });
  });

  test("a finished last record sends no notice", async () => {
    const { sendMessage, emit } = await install();
    await emit(
      "session_start",
      session("atlas", [
        record({
          sessionId: "s-ok",
          assignment_id: "0123abcd",
          cwd: fixture.atlasCode,
          state: "running",
        }),
        record({ sessionId: "s-ok", state: "finished" }),
      ]),
    );
    expect(sendMessage).not.toHaveBeenCalled();
  });
});

test("a run ended by delegate_stop is reported as stopped, not failed", async () => {
  const { tools, sendMessage } = await install();
  const { heldRun, received } = await startHeld(tools);
  const stopping = tools
    .get("delegate_stop")!
    .execute("id", {}, undefined, vi.fn(), session("atlas"));
  await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
  heldRun.reject(new Error("claude reported an error and produced no output"));
  await stopping;
  await vi.waitFor(() => expect(sendMessage).toHaveBeenCalled());
  const content = (sendMessage.mock.calls[0][0] as { content: string }).content;
  expect(content).toContain("stopped");
  expect(content).not.toContain("failed");
});

test("the tracker's stop ends the active run, so a lost claim stops editing", async () => {
  const { tools, handle } = await install();
  const { heldRun, received } = await startHeld(tools);
  expect(handle?.isRunActive()).toBe(true);
  const stopping = handle!.stop();
  await vi.waitFor(() => expect(received).toEqual([{ type: "stop" }]));
  heldRun.reject(new Error("stopped"));
  await stopping;
  expect(handle?.isRunActive()).toBe(false);
});

describe("only claude and agy are available to a worker", () => {
  const tableWith = (implement: { harness: string; model: string }) =>
    ({
      ...TABLE,
      models: { coder: { ...TABLE.models.coder, implement } },
    }) as unknown as typeof TABLE;

  test("delegate_modes lists only claude and agy, and only the table's modes with their harness and model", async () => {
    const { tools } = await install();
    const { details, content } = await run(tools.get("delegate_modes"), {}, session());
    expect(details.harnesses.map(({ name }) => name).sort()).toEqual(["agy", "claude"]);
    expect(details.modes).toEqual(
      Object.entries(TABLE.models.coder).map(([name, row]) => ({
        name,
        harness: row.harness,
        model: row.model,
        tier: undefined,
        description: `${name} mode`,
      })),
    );
    expect(content[0].text).not.toMatch(/codex|opencode|amp|devin/);
  });

  test.each(["codex", "opencode", "amp", "omp", "devin"])(
    "delegate_modes cannot list %s",
    async (harness) => {
      const { tools } = await install();
      await expect(run(tools.get("delegate_modes"), { harness }, session())).rejects.toThrow(
        /harness/,
      );
    },
  );

  test.each(["claude", "agy"])(
    "delegate_modes lists only %s when filtered to it",
    async (harness) => {
      const { tools } = await install();
      const { details } = await run(tools.get("delegate_modes"), { harness }, session());
      expect(details.harnesses.map(({ name }) => name)).toEqual([harness]);
      expect(details.modes.length).toBeGreaterThan(0);
      expect(details.modes.map((mode) => mode.harness)).toEqual(details.modes.map(() => harness));
      expect(details.modes.map((mode) => mode.name)).toEqual(
        Object.entries(TABLE.models.coder)
          .filter(([, row]) => row.harness === harness)
          .map(([name]) => name),
      );
    },
  );

  test("the run tool schema does not offer a harness or model choice", async () => {
    const { tools } = await install();
    const { properties } = tools.get("delegate")!.parameters;
    expect(properties).not.toHaveProperty("harness");
    expect(properties).not.toHaveProperty("model");
  });

  test.each(["codex", "opencode", "amp", "omp", "devin", "claude", "agy"])(
    "a call passing harness %s is refused with a clear error and no run starts",
    async (harness) => {
      const { tools } = await install();
      hold();
      await expect(
        run(tools.get("delegate"), { task: "x", harness }, session("atlas")),
      ).rejects.toThrow(/Delegation cannot start.*harness/s);
      expect(held()).toHaveLength(0);
    },
  );

  test("a call passing a model is refused with a clear error and no run starts", async () => {
    const { tools } = await install();
    hold();
    await expect(
      run(tools.get("delegate"), { task: "x", model: "opus" }, session("atlas")),
    ).rejects.toThrow(/Delegation cannot start.*model/s);
    expect(held()).toHaveLength(0);
  });

  test.each(["codex", "opencode", "amp", "omp", "devin"])(
    "a config row naming %s is refused and no run starts",
    async (harness) => {
      const { tools } = await install(
        vi.fn(),
        {},
        undefined,
        "coder",
        tableWith({ harness, model: "m" }),
      );
      hold();
      await expect(run(tools.get("delegate"), { task: "x" }, session("atlas"))).rejects.toThrow(
        /Delegation cannot start.*(claude|agy)/s,
      );
      expect(held()).toHaveLength(0);
    },
  );

  test("changing only the config row changes the harness that runs", async () => {
    const onClaude = await install(
      vi.fn(),
      paths,
      undefined,
      "coder",
      tableWith({ harness: "claude", model: "m1" }),
    );
    const first = await run(onClaude.tools.get("delegate"), { task: "x" }, session("atlas"));
    const onAgy = await install(
      vi.fn(),
      paths,
      undefined,
      "coder",
      tableWith({ harness: "agy", model: "m2" }),
    );
    const second = await run(onAgy.tools.get("delegate"), { task: "x" }, session("atlas"));
    expect(first.details.params).toMatchObject({ harness: "claude", model: "m1" });
    expect(first.details.command).toContain("/opt/proxy.js");
    expect(second.details.params).toMatchObject({ harness: "agy", model: "m2" });
    expect(second.details.acpCommand).toContain("/opt/agy-proxy.js");
    expect(second.details.acpCommand).toContain("m2");
  });

  test("the start message names the harness and model of the run", async () => {
    const { tools } = await install();
    const { result } = await startHeld(tools);
    const text = result.content[0].text;
    expect(text).toContain(TABLE.models.coder.implement.harness);
    expect(text).toContain(TABLE.models.coder.implement.model);
  });

  test("delegate_status names the harness and model of each run", async () => {
    const { tools } = await install();
    await startHeld(tools);
    const { content } = await tools
      .get("delegate_status")!
      .execute("id", {}, undefined, vi.fn(), session("atlas"));
    expect(content[0].text).toContain(TABLE.models.coder.implement.harness);
    expect(content[0].text).toContain(TABLE.models.coder.implement.model);
  });
});
