import { execFile } from "node:child_process";
import { promisify } from "node:util";

/** The part of pi-harness-delegate's `Harness` contract this module reads and builds. */
export interface Harness {
  name: string;
  displayName: string;
  binary: string;
  detect(): Promise<{ ok: boolean; version?: string; hint?: string }>;
  buildArgs(opts: { model?: string; addDirs?: string[] }): string[];
  parseLine: (...args: never[]) => unknown;
  extractResult: (...args: never[]) => unknown;
  [key: string]: unknown;
}

const execFileAsync = promisify(execFile);
const PERMISSIONS = { readonly: ["plan"], edit: ["accept-edits"], danger: ["auto"] };

/**
 * The Antigravity CLI over ACP. Its JSON-RPC lines are the same ACP as devin's, so devin's parser reads them.
 * `--model` is read by the agy proxy, which sets it on the session: `agy acp` has no model flag.
 */
export function agyHarness(devin: Harness): Harness {
  return {
    name: "agy",
    displayName: "Antigravity",
    binary: "agy",
    transport: "acp",
    supportsTransports: ["acp"],
    async detect() {
      try {
        const { stdout } = await execFileAsync("agy", ["--version"], { timeout: 5000 });
        return { ok: true, version: stdout.trim() };
      } catch {
        return {
          ok: false,
          hint: "Install the Antigravity CLI and sign in with: agy acp --login",
        };
      }
    },
    buildArgs: (opts) => [
      "acp",
      ...(opts.model ? ["--model", opts.model] : []),
      ...(opts.addDirs ?? []).flatMap((dir) => ["--add-dir", dir]),
    ],
    parseLine: devin.parseLine,
    extractResult: devin.extractResult,
    permissionMap: PERMISSIONS,
    acpPermissionMap: PERMISSIONS,
    safeNativePermissions: ["plan", "accept-edits"],
    readonlyNativePermissions: ["plan"],
  };
}
