/**
 * Starts a delegated harness in place of its own binary: `harness-launcher <binary> <args…>`. For a run the worker
 * watches (its channel is in the environment) the harness leads its own process group, and the launcher reports
 * that group to the worker, so the worker can stop the harness and everything it started even after the package
 * has SIGKILLed the launcher. Without a channel nothing would reap such a group, so the harness stays in the
 * launcher's group, as a direct child would.
 */
import { spawn } from "node:child_process";
import { constants } from "node:os";
import { pathToFileURL } from "node:url";
import { connectChannel } from "./delegate-channel.ts";
import { signalGroup } from "./process-group.ts";

/** Runs the harness and resolves to its exit code, or 128 plus the signal that ended it. */
export async function launch({
  argv,
  env,
}: {
  argv: string[];
  env: NodeJS.ProcessEnv;
}): Promise<number> {
  const [binary, ...args] = argv;
  if (!binary) {
    process.stderr.write("harness-launcher: no harness command given\n");
    return 2;
  }
  const { BATTUTA_DELEGATE_SOCKET: socket, BATTUTA_DELEGATE_TOKEN: token } = env;
  const watched = Boolean(socket && token);
  const child = spawn(binary, args, { stdio: "inherit", detached: watched, env });
  const exit = new Promise<number>((resolve) => {
    // The package names `node` in its own errors, so name the real harness here; 127 is the shell's "not found".
    child.once("error", (error) => {
      process.stderr.write(`failed to start ${binary}: ${error.message}\n`);
      resolve(127);
    });
    child.once("exit", (code, signal) =>
      resolve(code ?? 128 + (signal ? constants.signals[signal] : 0)),
    );
  });
  const pid = child.pid;
  for (const signal of ["SIGTERM", "SIGINT"] as const)
    process.on(signal, () => {
      if (pid === undefined) return;
      if (watched) signalGroup(pid, signal);
      else child.kill(signal);
    });
  if (watched && pid !== undefined) {
    try {
      const channel = await connectChannel(socket!, token!, "launcher");
      channel.send({ type: "launched", pgid: pid });
      channel.close();
    } catch {
      // A worker that is gone cannot watch the run; the harness still runs to its end.
    }
  }
  return exit;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  process.exitCode = await launch({ argv: process.argv.slice(2), env: process.env });
