import { promises as fs } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { currentBinding, type DelegateSettings, type WorkerType } from "./contracts.ts";
import { agyHarness, type Harness } from "./agy-harness.ts";
import { delegatePlan } from "./delegation.ts";
import type { RunTracker } from "./types.ts";
import { preapprovedDirs, resolveAddDirs, resolveDelegationCwd } from "./delegation-cwd.ts";
import {
  createDelegateRuns,
  interruptedNotice,
  sessionRecords,
  type DelegateRuns,
  type Execute,
  type ToolResult,
} from "./delegate-runs.ts";

type Tool = Parameters<ExtensionAPI["registerTool"]>[0];

/** The task of a run resumed after a stall: its session already holds the original brief. */
const RESUME_TASK =
  "Your previous process stopped making progress and was restarted. Check the current state of the work, then continue the task without repeating steps that are already done.";

/** The package as pi installs it inside a bot profile: `<profile>/npm/node_modules/pi-harness-delegate`. */
const PACKAGE_ENTRY = join("npm", "node_modules", "pi-harness-delegate", "extensions", "index.ts");

/**
 * The packages the delegate package imports at runtime. They resolve from pi-coding-agent's own installation,
 * so the package uses the same copies pi does, wherever the bot profile is installed.
 */
function hostAliases(): Record<string, string> {
  const piUrl = import.meta.resolve("@earendil-works/pi-coding-agent");
  const fromPi = createRequire(new URL("../package.json", piUrl));
  return {
    "@earendil-works/pi-coding-agent": fileURLToPath(piUrl),
    "@earendil-works/pi-tui": fromPi.resolve("@earendil-works/pi-tui"),
    typebox: fromPi.resolve("typebox"),
  };
}

async function exists(path: string): Promise<boolean> {
  return fs.stat(path).then(
    () => true,
    () => false,
  );
}

/** The package's deprecated alias always runs claude, whatever the table says, so workers never get it. */
const DROPPED_TOOLS = new Set(["claude_delegate"]);

function boundAssignment(ctx: Pick<ExtensionContext, "sessionManager">) {
  const binding = currentBinding(ctx);
  if (!binding)
    throw new Error(
      "Delegation cannot start: this session is not bound to an assignment, so no project folder can be resolved. No default directory is used.",
    );
  return binding;
}

/** The table picks harness and model, and the budget cap is not enforceable across harnesses: never passed on. */
const TABLE_PARAMS = new Set(["harness", "model", "maxBudgetUsd"]);
const withoutTableParams = (params: object) =>
  Object.fromEntries(Object.entries(params).filter(([key]) => !TABLE_PARAMS.has(key)));

/** The worker's delegate settings and type; undefined while the settings are not loaded. */
type DelegateTable = () => { settings: DelegateSettings; workerType: WorkerType } | undefined;

/**
 * A run tool that starts in the background in the run folder: the explicit `cwd` when given (for example a worktree
 * or the assignment's work folder), otherwise the assignment's code folder. It runs on the harness and model the
 * settings table gives the worker type and mode.
 */
function inProject(
  tool: Tool,
  projectsRoot: string,
  runs: () => DelegateRuns | undefined,
  table: DelegateTable,
): Tool {
  const schema = tool.parameters as unknown as {
    properties: Record<string, unknown>;
    required?: string[];
  };
  const properties = withoutTableParams(schema.properties);
  return {
    ...tool,
    description: `${tool.description} Starts in the background in the assignment project's code folder, or in \`cwd\`; questions and the result arrive as messages.`,
    parameters: {
      ...schema,
      required: [...new Set([...(schema.required ?? []), "mode"])],
      properties: {
        ...properties,
        mode: Type.String({
          description:
            "The phase of the work: one of the modes listed for this worker under delegation. It sets the harness and model.",
        }),
        cwd: Type.String({
          description:
            "Absolute path of an existing folder to run in, such as a worktree or this assignment's work folder. Omit for the project code folder.",
        }),
        addDirs: Type.Optional(
          Type.Array(Type.String(), {
            description:
              "Absolute paths of existing folders the harness may edit and use, pre-approved for this run, wherever they are (for example a folder under ~/.battuta). Each must exist.",
          }),
        ),
      },
    },
    async execute(id, params, _signal, _onUpdate, ctx) {
      const active = runs();
      if (!active) throw new Error("Delegation cannot start: the worker session has not started.");
      const loaded = table();
      if (!loaded) throw new Error("Delegation cannot start: lifecycle settings are not loaded.");
      const {
        cwd: requested,
        mode,
        addDirs,
        ...rest
      } = withoutTableParams(params as object) as {
        cwd?: string;
        sessionId?: string;
        mode: string;
        resumeFanout?: string;
        addDirs?: string[];
      };
      // Fan-out members would share one run's token and process group.
      if (rest.resumeFanout !== undefined)
        throw new Error(
          "Delegation cannot start: fan-out is not supported for workers; call delegate once per mode.",
        );
      const binding = boundAssignment(ctx);
      const plan = delegatePlan(loaded.settings, loaded.workerType, mode, binding.difficulty);
      const call = { ...rest, mode, harness: plan.harness, model: plan.model };
      // A resumed session belongs to this assignment and continues in the folder it started in.
      const resumed =
        rest.sessionId === undefined ? undefined : sessionRecords(ctx).get(rest.sessionId);
      if (rest.sessionId !== undefined && !resumed)
        throw new Error(
          `Delegation cannot start: session ${rest.sessionId} was not started for this assignment.`,
        );
      if (resumed && resumed.assignment_id !== binding.assignment_id)
        throw new Error("Delegation cannot start: session belongs to another assignment.");
      if (resumed && resumed.harness !== plan.harness)
        throw new Error(
          `Delegation cannot start: session ${rest.sessionId} ran on ${resumed.harness}, but mode "${mode}" runs on ${plan.harness}; start a new run instead.`,
        );
      const { cwd, codeFolder, workFolder } = await resolveDelegationCwd({
        project: binding.project,
        assignmentId: binding.assignment_id,
        cwd: requested ?? resumed?.cwd,
        projectsRoot,
      });
      if (resumed && cwd !== resumed.cwd)
        throw new Error(
          `Delegation cannot start: session ${rest.sessionId} ran in ${resumed.cwd}; a resumed run stays in its original folder.`,
        );
      const extra = await resolveAddDirs(addDirs);
      const dirs = await preapprovedDirs({ codeFolder, workFolder, cwd, extra });
      // No UI for the package: its confirmations (outside addDirs, danger) refuse at once instead of waiting.
      // The session's trust covers the worker's own profile, not the run folder: a folder's own run templates
      // could raise a run's permission tier or run a host command, so they never load.
      const projectCtx = Object.create(ctx, {
        cwd: { value: cwd },
        hasUI: { value: false },
        isProjectTrusted: { value: () => false },
      }) as typeof ctx;
      const execute =
        (params: object): Execute =>
        (signal, onUpdate) =>
          tool.execute(id, params, signal, onUpdate, projectCtx) as Promise<ToolResult>;
      return active.start({
        assignmentId: binding.assignment_id,
        cwd,
        dirs,
        harness: plan.harness,
        effort: plan.effort,
        execute: execute(call),
        // Only while the session still works on this assignment.
        resume: (sessionId) =>
          currentBinding(ctx)?.assignment_id === binding.assignment_id
            ? execute({ ...call, sessionId, task: RESUME_TASK })
            : undefined,
      }) as ReturnType<Tool["execute"]>;
    },
  };
}

const ORIGINAL = Symbol.for("battuta.delegate.original");
type BuildArgs = (opts: unknown) => string[];
type LaunchableHarness = {
  binary: string;
  parseLine?: unknown;
  extractResult?: unknown;
  buildArgs: BuildArgs;
  buildAcpArgs?: BuildArgs;
  [ORIGINAL]?: { binary: string; buildArgs: BuildArgs; buildAcpArgs?: BuildArgs };
};

/**
 * Makes the package start every harness through the launcher, under the worker's own Node, so a watched run's
 * harness leads its own process group. A harness with a proxy (claude, agy) runs that proxy in place of its binary.
 */
export function routeThroughLauncher(
  harnesses: Record<string, LaunchableHarness>,
  paths: { launcher: string; proxies: Partial<Record<string, string>> },
): void {
  for (const [name, harness] of Object.entries(harnesses)) {
    const original = (harness[ORIGINAL] ??= {
      binary: harness.binary,
      buildArgs: harness.buildArgs,
      ...(harness.buildAcpArgs ? { buildAcpArgs: harness.buildAcpArgs } : {}),
    });
    const proxy = paths.proxies[name];
    const real = proxy ? [process.execPath, proxy] : [original.binary];
    const wrap =
      (build: BuildArgs): BuildArgs =>
      (opts) => [paths.launcher, ...real, ...build.call(harness, opts)];
    harness.binary = process.execPath;
    harness.buildArgs = wrap(original.buildArgs);
    if (original.buildAcpArgs) harness.buildAcpArgs = wrap(original.buildAcpArgs);
  }
}

/** A compiled script next to the bundled extension in a release, or its source beside this file. */
async function beside(name: string): Promise<string> {
  const compiled = fileURLToPath(new URL(`./${name}.js`, import.meta.url));
  return (await exists(compiled))
    ? compiled
    : fileURLToPath(new URL(`./${name}.ts`, import.meta.url));
}

const runId = Type.Optional(
  Type.String({
    description: "The run id from delegate's result; needed when several runs are active.",
  }),
);
const RunControlParameters = {
  reply: Type.Object({
    runId,
    text: Type.String({
      description:
        "The answer, or guidance for the running delegated session when no requestId is given.",
    }),
    requestId: Type.Optional(
      Type.String({ description: "The id of the question or permission request being answered." }),
    ),
    allow: Type.Optional(
      Type.Boolean({ description: "For a permission request: false denies it. Defaults to true." }),
    ),
  }),
  run: Type.Object({ runId }),
};

function controlTools(runs: () => DelegateRuns | undefined): Tool[] {
  const required = () => {
    const active = runs();
    if (!active)
      throw new Error("Delegation is not available: the worker session has not started.");
    return active;
  };
  const result = (text: string) => ({ content: [{ type: "text" as const, text }], details: {} });
  return [
    {
      name: "delegate_reply",
      label: "Reply to a delegated run",
      description:
        "Answer a delegated run's question or permission request (requestId), or send a run guidance (no requestId).",
      parameters: RunControlParameters.reply,
      execute: (_id, params) =>
        Promise.resolve().then(() =>
          result(
            required().reply(
              params as { text: string; requestId?: string; allow?: boolean; runId?: string },
            ),
          ),
        ),
    },
    {
      name: "delegate_status",
      label: "Delegated run status",
      description:
        "Show a delegated run's progress, pending requests and session id, or every run's without runId.",
      parameters: RunControlParameters.run,
      execute: (_id, params) =>
        Promise.resolve().then(() =>
          result(required().status((params as { runId?: string }).runId)),
        ),
    },
    {
      name: "delegate_stop",
      label: "Stop a delegated run",
      description: "Stop a delegated run, or every run without runId.",
      parameters: RunControlParameters.run,
      execute: async (_id, params) =>
        result(await required().stop((params as { runId?: string }).runId)),
    },
  ] as Tool[];
}

/**
 * Registers pi-harness-delegate's tools with the run tools executing in the run folder (the explicit `cwd`,
 * otherwise the assignment project's code folder) instead of the worker's own cwd. The package is installed
 * without loading its own extension (see the manifest's `pi_library`), so this is the only `delegate`. A bot
 * without the package gets no delegation.
 */
export async function registerProjectDelegate(
  pi: ExtensionAPI,
  {
    profileDir,
    projectsRoot,
    log = console.error,
    proxyPath,
    agyProxyPath,
    launcherPath,
    limits,
    delegate,
  }: {
    profileDir: string;
    projectsRoot: string;
    log?: (message: string) => void;
    /** The Claude proxy script; defaults to the one shipped beside this extension. */
    proxyPath?: string;
    /** The agy proxy script; defaults to the one shipped beside this extension. */
    agyProxyPath?: string;
    /** The harness launcher script; defaults to the one shipped beside this extension. */
    launcherPath?: string;
    /** From the worker's lifecycle settings; undefined while they are not loaded. */
    limits: () => { maxRuns: number; inactivityMs: number } | undefined;
    /** The delegate settings table and the worker's type; undefined while the settings are not loaded. */
    delegate: DelegateTable;
  },
): Promise<RunTracker | undefined> {
  const entry = join(profileDir, PACKAGE_ENTRY);
  if (!(await exists(entry))) {
    // Error level, and the worker keeps running without delegation: a missing package must never pass silently.
    log(
      `pi-harness-delegate is not installed at ${entry}: delegate and delegate_modes are NOT registered, so no delegated run can start.`,
    );
    return;
  }
  // Node cannot import a .ts file under node_modules natively, so load it with jiti as pi loads extensions.
  // jiti is imported here, not at module top, so a missing or broken copy disables delegation only: the rest of
  // the worker extension (report_execution_result, the coordinator) still loads. fsCache is off so that nothing
  // is written into the installed profile.
  let install: (pi: ExtensionAPI) => void | Promise<void>;
  let harnesses: Record<string, LaunchableHarness> | undefined;
  try {
    const { createJiti } = await import("jiti");
    const jiti = createJiti(import.meta.url, { alias: hostAliases(), fsCache: false });
    install = await jiti.import<(pi: ExtensionAPI) => void | Promise<void>>(entry, {
      default: true,
    });
    // The same jiti instance, so this is the registry module the package's engine reads.
    const registry = await jiti.import<{ HARNESSES?: Record<string, LaunchableHarness> }>(
      join(dirname(entry), "harnesses", "registry.ts"),
    );
    harnesses = registry.HARNESSES;
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    log(
      `pi-harness-delegate could not be loaded from ${entry} (${reason}): delegate and delegate_modes are NOT registered, so no delegated run can start.`,
    );
    return;
  }
  if (!harnesses || typeof harnesses.claude?.buildArgs !== "function") {
    log(
      `pi-harness-delegate at ${entry} has no claude harness to supervise: delegate and delegate_modes are NOT registered, so no delegated run can start.`,
    );
    return;
  }
  if (
    typeof harnesses.devin?.parseLine === "function" &&
    typeof harnesses.devin?.extractResult === "function"
  )
    harnesses.agy = agyHarness(harnesses.devin as Harness) as unknown as LaunchableHarness;
  else
    log(
      `pi-harness-delegate at ${entry} has no devin harness to read ACP with: the agy harness is NOT registered, so no delegated run can start on Antigravity.`,
    );
  routeThroughLauncher(harnesses, {
    launcher: launcherPath ?? (await beside("harness-launcher")),
    proxies: {
      claude: proxyPath ?? (await beside("claude-proxy")),
      agy: agyProxyPath ?? (await beside("agy-proxy")),
    },
  });
  // Runs and their socket belong to one Pi session: Pi reloads extensions when it replaces the session.
  let runs: DelegateRuns | undefined;
  pi.on("session_start", async (_event, ctx) => {
    if (!runs) {
      const loaded = limits();
      if (!loaded) {
        log(
          "Lifecycle settings are not loaded: delegated runs are NOT available, so no delegated run can start.",
        );
        return;
      }
      runs = await createDelegateRuns(pi, loaded);
    }
    const notice = interruptedNotice(ctx);
    if (notice)
      pi.sendMessage(
        { customType: "delegate-run", content: notice, display: true },
        { triggerTurn: false },
      );
  });
  pi.on("session_shutdown", async () => {
    await runs?.close();
    runs = undefined;
  });
  await install(
    new Proxy(pi, {
      get(target, property) {
        if (property === "registerTool")
          return (tool: Tool) => {
            if (DROPPED_TOOLS.has(tool.name)) return;
            target.registerTool(
              tool.name === "delegate" ? inProject(tool, projectsRoot, () => runs, delegate) : tool,
            );
          };
        const value: unknown = Reflect.get(target, property);
        return typeof value === "function" ? (value as () => unknown).bind(target) : value;
      },
    }),
  );
  for (const tool of controlTools(() => runs)) pi.registerTool(tool);
  return {
    isRunActive: () => runs?.active ?? false,
    stop: async () => {
      await runs?.stop();
    },
  };
}
