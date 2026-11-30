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
  session: { readonly ended: boolean; close: () => void };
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
export function fencedSessions(shared: SessionRegistryLike): {
  view: SessionRegistryLike;
  fence: () => void;
} {
  let fenced = false;
  return {
    view: {
      get: (key) => (fenced ? undefined : shared.get(key)),
      set: (key, managed) => {
        if (fenced) managed.session.close();
        else shared.set(key, managed);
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
    const { view, fence } = fencedSessions(shared);
    const stream = modules.stream(model, context, options, {
      ...modules.defaultDeps,
      sessions: view,
    });
    // Seen as the package pushes, before it starts its own per-frame deadline: the wrapper's clock always
    // expires first, so the graceful interrupt runs before the package's hard timeout.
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
        const live = shared.get(key) !== undefined;
        fence();
        if (live) shared.drop(key);
      },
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

/**
 * Register the direct-SDK provider with the inactivity clock. Returns false, with an error-level log, when the
 * package cannot be loaded; Pi then keeps the package's own provider and its 180 s per-frame timeout.
 * An invalid WORKER_CLAUDE_INACTIVITY_TIMEOUT_MS throws.
 */
export async function registerClaudeInactivity(
  pi: ExtensionAPI,
  {
    profileDir,
    env = process.env,
    log = (message) => console.error(`[assignment-worker] ${message}`),
    load = loadDirectSdk,
  }: {
    profileDir: string;
    env?: Record<string, string | undefined>;
    log?: (message: string) => void;
    load?: (profileDir: string) => Promise<DirectSdkModules>;
  },
): Promise<boolean> {
  const timeoutMs = claudeInactivityTimeoutMs(env);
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
