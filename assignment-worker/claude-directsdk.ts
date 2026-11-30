/**
 * Puts the worker's inactivity clock (claude-inactivity.ts) in front of the direct Claude SDK provider.
 *
 * pi-claude-directsdk registers a native Pi provider whose `streamSimple` runs one Claude Code session per Pi
 * conversation. This module loads the same installed package, builds the provider from it, and registers it again
 * under the same id with a wrapped `streamSimple`; Pi keeps one native provider per id, and the last registration
 * wins. The package itself is neither forked nor edited.
 */
import { promises as fs } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import {
  DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS,
  INTERRUPT_WINDOW_MS,
  claudeInactivityTimeoutMs,
  withInactivityTimeout,
  type CallOptions,
  type EventStreamLike,
  type InnerCall,
  type ModelLike,
  type StreamEvent,
} from "./claude-inactivity.ts";

export const PROVIDER_ID = "claude-directsdk";
/** The version pinned in bots/worker/bot.toml; the wrapper relies on its stream and session internals. */
export const PINNED_VERSION = "1.0.2";
/** The package as pi installs it inside a bot profile. */
const PACKAGE_DIR = join("npm", "node_modules", "pi-claude-directsdk");

/** pi-ai's `Provider`: the argument of the single-argument `registerProvider` overload. */
type NativeProvider = ExtensionAPI["registerProvider"] extends {
  (provider: infer P): void;
  (name: string, config: never): void;
}
  ? P
  : never;

/** pi-claude-directsdk's `ManagedSession`, reduced to what the wrapper reads. */
export interface ManagedSessionLike {
  session: {
    readonly ended: boolean;
    close: () => void;
    /** The package consumes every SDK frame through this (src/sdk/stream.ts, the step's frame loop). */
    nextFrame?: (timeoutMs: number) => Promise<unknown>;
  };
  ready?: Promise<void> | undefined;
}

/** pi-claude-directsdk's `SessionRegistry`: live Claude sessions keyed by Pi session id. */
export interface SessionRegistryLike {
  get: (key: string) => ManagedSessionLike | undefined;
  set: (key: string, managed: ManagedSessionLike) => void;
  /** Removes the entry and closes its Claude process. */
  drop: (key: string) => void;
  closeAll: () => void;
}

/** What the wrapper takes from the installed package. */
export interface DirectSdkModules {
  createProvider: (report: (message: string) => void) => NativeProvider;
  /** `streamClaudeDirectSdk(model, context, options, deps)` from src/sdk/stream.ts. */
  stream: (
    model: unknown,
    context: unknown,
    options: unknown,
    deps: Record<string, unknown>,
  ) => EventStreamLike;
  defaultDeps: Record<string, unknown>;
  createRegistry: () => SessionRegistryLike;
  createStream: () => EventStreamLike;
}

/**
 * A view of the shared sessions for one call. Once fenced, the call can no longer read, replace, or drop a
 * shared session, and a session it opens late is closed at once. A call abandoned after a stall then cannot
 * close the process of the recovery attempt that replaced it.
 */
export function fencedSessions(
  shared: SessionRegistryLike,
  /** Called with every session the unfenced call reads or opens. */
  onSession: (managed: ManagedSessionLike) => void = () => {},
): {
  view: SessionRegistryLike;
  fence: () => void;
} {
  let fenced = false;
  return {
    view: {
      get: (key) => {
        if (fenced) return undefined;
        const managed = shared.get(key);
        if (managed) onSession(managed);
        return managed;
      },
      set: (key, managed) => {
        if (fenced) managed.session.close();
        else {
          onSession(managed);
          shared.set(key, managed);
        }
      },
      drop: (key) => {
        if (!fenced) shared.drop(key);
      },
      closeAll: () => {
        if (!fenced) shared.closeAll();
      },
    },
    fence: () => {
      fenced = true;
    },
  };
}

/** Polling interval for a closed session's `ended` flag; the package exposes no end event. */
const ENDED_POLL_MS = 50;

/** Per Claude session: the activity callback of the call currently reading its frames. */
const frameHooks = new WeakMap<object, { current: (() => void) | undefined }>();

/**
 * Routes every SDK frame the package consumes from `managed` to `onActivity`, including frames that produce no Pi
 * event (assistant, system, rate_limit_event, and stream events such as input_json_delta). The session is shared
 * across calls, so its `nextFrame` is wrapped once and dispatches to the call that last claimed it.
 */
function claimFrames(managed: ManagedSessionLike, onActivity: () => void): () => void {
  const session = managed.session;
  let hook = frameHooks.get(session);
  if (!hook && typeof session.nextFrame === "function") {
    const created: { current: (() => void) | undefined } = { current: undefined };
    const next = session.nextFrame.bind(session);
    session.nextFrame = (timeoutMs: number) =>
      next(timeoutMs).then((frame) => {
        created.current?.();
        return frame;
      });
    frameHooks.set(session, created);
    hook = created;
  }
  if (hook) hook.current = onActivity;
  return () => {
    if (hook?.current === onActivity) hook.current = undefined;
  };
}

/** Starts direct-SDK calls against `shared`, in the form `withInactivityTimeout` controls. */
export function directSdkCalls(modules: DirectSdkModules, shared: SessionRegistryLike) {
  return (
    model: ModelLike,
    context: unknown,
    options: CallOptions,
    onActivity: () => void,
  ): InnerCall => {
    // The package keys sessions by Pi's session id; a recovery attempt reuses the key, so the step's next call
    // finds the fresh session instead of leaving it orphaned.
    const key = options.sessionId ?? "default";
    // The last session this call used: after it is closed, its `ended` flag is the exit signal.
    let used: ManagedSessionLike | undefined;
    let release = (): void => {};
    const { view, fence } = fencedSessions(shared, (managed) => {
      if (used !== managed) release();
      used = managed;
      release = claimFrames(managed, onActivity);
    });
    const stream = modules.stream(model, context, options, {
      ...modules.defaultDeps,
      sessions: view,
    });
    // Every Pi event also resets the clock. The wrapper's clock expires first because the package's own per-frame
    // deadline (options.timeoutMs) is the backstop, strictly later than the clock plus the interrupt window.
    // The wrapper reports an aborted call to Pi at once, but the package settles the interrupted turn only when
    // its own frame loop ends, and only then sets `managed.ready`. Until that point a next call on the same key
    // would find the session without a `ready` gate and could open a second process. So an aborted call publishes
    // a gate itself: the end of its stream (bounded by the interrupt window), then whatever the package left.
    const settled = stream.result().then(
      () => undefined,
      () => undefined,
    );
    options.signal?.addEventListener(
      "abort",
      () => {
        const managed = used ?? shared.get(key);
        if (!managed) return;
        let timer: ReturnType<typeof setTimeout> | undefined;
        const bound = new Promise<void>((resolve) => {
          timer = setTimeout(resolve, INTERRUPT_WINDOW_MS);
        });
        const gate: Promise<void> = Promise.race([settled, bound]).then(async () => {
          clearTimeout(timer);
          if (managed.ready === gate) managed.ready = undefined;
          else await managed.ready;
        });
        managed.ready = gate;
      },
      { once: true },
    );
    const push = stream.push.bind(stream);
    stream.push = (event: StreamEvent) => {
      onActivity();
      push(event);
    };
    return {
      stream,
      async interruptOutcome() {
        const managed = shared.get(key);
        if (!managed) return false;
        await managed.ready;
        return shared.get(key) === managed && !managed.session.ended;
      },
      terminate() {
        const managed = shared.get(key);
        fence();
        release();
        used ??= managed;
        if (managed) shared.drop(key);
      },
      /**
       * `ManagedSession.session.ended` turns true when the package's pump over the SDK query finishes, after
       * `Query.close()` (the SDK's documented forceful termination of the CLI subprocess). The SDK exposes no exit
       * promise and no PID, so OS-level process exit is not observable here; the end of the query is the closest
       * public signal. The wrapper bounds this wait (EXIT_WAIT_MS).
       */
      exited: (signal: AbortSignal) =>
        new Promise<void>((resolve) => {
          let poll: ReturnType<typeof setTimeout> | undefined;
          // The wrapper aborts once it stops waiting; polling stops with it.
          signal.addEventListener("abort", () => clearTimeout(poll), { once: true });
          const check = (): void => {
            if (!used || used.session.ended) resolve();
            else if (!signal.aborted) poll = setTimeout(check, ENDED_POLL_MS);
          };
          check();
        }),
    };
  };
}

/** Aliases that resolve the package's pi imports to the host pi, as pi's own extension loader does. */
function hostAliases(): Record<string, string> {
  const piEntry = fileURLToPath(import.meta.resolve("@earendil-works/pi-coding-agent"));
  const piAiView = join(dirname(piEntry), "core", "extensions", "pi-ai-extension-view.js");
  return {
    "@earendil-works/pi-coding-agent": piEntry,
    "@earendil-works/pi-ai/compat": piAiView,
    "@earendil-works/pi-ai": piAiView,
  };
}

/** Load the installed package; refuses any version other than PINNED_VERSION. */
export async function loadDirectSdk(profileDir: string): Promise<DirectSdkModules> {
  const root = join(profileDir, PACKAGE_DIR);
  const manifest = JSON.parse(await fs.readFile(join(root, "package.json"), "utf8")) as {
    version?: unknown;
  };
  if (manifest.version !== PINNED_VERSION)
    throw new Error(
      `pi-claude-directsdk ${String(manifest.version)} is installed, but the wrapper is verified against ${PINNED_VERSION}`,
    );
  const { createJiti } = await import("jiti");
  // fsCache off: nothing is written into the installed profile.
  const jiti = createJiti(import.meta.url, { alias: hostAliases(), fsCache: false });
  const provider = await jiti.import<{
    createDirectSdkProvider: DirectSdkModules["createProvider"];
  }>(join(root, "src", "provider.ts"));
  const transport = await jiti.import<{
    streamClaudeDirectSdk: DirectSdkModules["stream"];
    defaultDeps: Record<string, unknown>;
    SessionRegistry: new () => SessionRegistryLike;
  }>(join(root, "src", "sdk", "stream.ts"));
  const piAi = await jiti.import<{ createAssistantMessageEventStream: () => EventStreamLike }>(
    "@earendil-works/pi-ai/compat",
  );
  return {
    createProvider: provider.createDirectSdkProvider,
    stream: transport.streamClaudeDirectSdk,
    defaultDeps: transport.defaultDeps,
    createRegistry: () => new transport.SessionRegistry(),
    createStream: piAi.createAssistantMessageEventStream,
  };
}

/** The profile settings file's text, or undefined when it does not exist. */
async function readProfileSettings(path: string): Promise<string | undefined> {
  try {
    return await fs.readFile(path, "utf8");
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === "ENOENT") return undefined;
    throw error;
  }
}

/** The inactivity limit from the profile settings file: the default when the file or key is absent. */
export async function configuredInactivityTimeoutMs(
  path: string,
  readSettings: (path: string) => Promise<string | undefined> = readProfileSettings,
): Promise<number> {
  const text = await readSettings(path);
  if (text === undefined) return DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS;
  let settings: unknown;
  try {
    settings = JSON.parse(text);
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    throw new Error(`Profile settings ${path} is not valid JSON (${reason})`, { cause: error });
  }
  const section =
    settings !== null && typeof settings === "object"
      ? (settings as Record<string, unknown>).battutaClaudeInactivity
      : undefined;
  if (section === undefined) return DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS;
  if (section === null || typeof section !== "object" || Array.isArray(section))
    return claudeInactivityTimeoutMs(section);
  const value = (section as Record<string, unknown>).timeoutMs;
  if (value === undefined) return DEFAULT_CLAUDE_INACTIVITY_TIMEOUT_MS;
  return claudeInactivityTimeoutMs(value);
}

/**
 * Register the direct-SDK provider with the inactivity clock. Returns false, with an error-level log, when the
 * package cannot be loaded; Pi then keeps the package's own provider and its 180 s per-frame timeout.
 * The limit comes from the profile's settings.json (`battutaClaudeInactivity.timeoutMs`, generated from bot.toml);
 * a missing file or key means the default. An unreadable settings file or an invalid value throws.
 */
export async function registerClaudeInactivity(
  pi: ExtensionAPI,
  {
    profileDir,
    log = (message) => console.error(`[assignment-worker] ${message}`),
    load = loadDirectSdk,
    readSettings = readProfileSettings,
  }: {
    profileDir: string;
    log?: (message: string) => void;
    load?: (profileDir: string) => Promise<DirectSdkModules>;
    /** Returns the settings file's text, or undefined when the file does not exist. */
    readSettings?: (path: string) => Promise<string | undefined>;
  },
): Promise<boolean> {
  const timeoutMs = await configuredInactivityTimeoutMs(
    join(profileDir, "settings.json"),
    readSettings,
  );
  let modules: DirectSdkModules;
  try {
    modules = await load(profileDir);
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    log(
      `The Claude inactivity timeout is NOT active: pi-claude-directsdk could not be loaded from ${join(profileDir, PACKAGE_DIR)} (${reason}).`,
    );
    return false;
  }
  const shared = modules.createRegistry();
  const streamSimple = withInactivityTimeout({
    timeoutMs,
    start: directSdkCalls(modules, shared),
    createStream: () => modules.createStream(),
    log,
  }) as unknown as NativeProvider["streamSimple"];
  let provider: NativeProvider | undefined;
  // After every extension has loaded and pi has applied the package's own registration, so this one replaces it.
  pi.on("session_start", () => {
    provider ??= {
      ...modules.createProvider((message) => log(message)),
      stream: streamSimple as unknown as NativeProvider["stream"],
      streamSimple,
    };
    pi.registerProvider(provider);
  });
  // No Claude Code process outlives the Pi session that started it.
  pi.on("session_shutdown", () => shared.closeAll());
  return true;
}
