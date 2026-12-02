import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { afterEach, expect, test } from "vitest";
import { openChannel, type ChannelServer, type ProxyMessage } from "../delegate-channel.ts";
import { groupAlive, signalGroup, waitGroupGone } from "../process-group.ts";

const launcher = fileURLToPath(new URL("../harness-launcher.ts", import.meta.url));
const stub = fileURLToPath(new URL("./stub-harness.ts", import.meta.url));
const cleanup: (() => void)[] = [];
let channel: ChannelServer | undefined;
afterEach(async () => {
  for (const run of cleanup.splice(0)) run();
  await channel?.close();
  channel = undefined;
});

function start(args: string[], env: NodeJS.ProcessEnv = {}) {
  const base = { ...process.env };
  delete base.BATTUTA_DELEGATE_SOCKET;
  delete base.BATTUTA_DELEGATE_TOKEN;
  const proc = spawn(process.execPath, [launcher, ...args], {
    stdio: ["ignore", "pipe", "pipe"],
    env: { ...base, ...env },
  });
  let stderr = "";
  proc.stderr.on("data", (d: Buffer) => (stderr += d.toString()));
  const lines = createInterface({ input: proc.stdout });
  const firstLine = new Promise<string>((resolve) => lines.once("line", resolve));
  const exit = new Promise<number | null>((resolve) => proc.once("exit", (code) => resolve(code)));
  return { proc, firstLine, exit, stderr: () => stderr };
}

async function watched() {
  const messages: ProxyMessage[] = [];
  channel = await openChannel({ onMessage: (_t, m) => messages.push(m), onDisconnect: () => {} });
  channel.allow("t-1");
  const env = { BATTUTA_DELEGATE_SOCKET: channel.path, BATTUTA_DELEGATE_TOKEN: "t-1" };
  return { messages, env };
}

const until = async (check: () => boolean) => {
  for (let i = 0; i < 100 && !check(); i++) await new Promise((r) => setTimeout(r, 20));
};

test("passes stdout through and exits with the child's code", async () => {
  const run = start([process.execPath, stub, "exit", "3"]);
  expect(await run.firstLine).toBe("stub output");
  expect(await run.exit).toBe(3);
});

test("reports launched with a pgid that holds the child and grandchild", async () => {
  const { messages, env } = await watched();
  const run = start([process.execPath, stub], env);
  const { pid, grandchild } = JSON.parse(await run.firstLine) as {
    pid: number;
    grandchild: number;
  };
  await until(() => messages.length > 0);
  cleanup.push(() => signalGroup(pid, "SIGKILL"));
  expect(messages).toEqual([{ type: "launched", pgid: pid }]);
  expect(groupAlive(pid)).toBe(true);
  // The grandchild is in the harness's group: a group signal reaches it.
  expect(() => process.kill(grandchild, 0)).not.toThrow();
});

test("SIGKILL to the group ends the grandchild after the launcher itself was SIGKILLed", async () => {
  const { messages, env } = await watched();
  const run = start([process.execPath, stub], env);
  const { pid, grandchild } = JSON.parse(await run.firstLine) as {
    pid: number;
    grandchild: number;
  };
  await until(() => messages.length > 0);
  run.proc.kill("SIGKILL");
  await run.exit;
  expect(groupAlive(pid)).toBe(true);
  expect(signalGroup(pid, "SIGKILL")).toBe(true);
  expect(await waitGroupGone(pid, 2000)).toBe(true);
  expect(() => process.kill(grandchild, 0)).toThrow();
});

test("without a channel it runs in the launcher's group, not its own", async () => {
  const run = start([process.execPath, stub]);
  const { pid } = JSON.parse(await run.firstLine) as { pid: number };
  cleanup.push(() => run.proc.kill("SIGTERM"));
  expect(groupAlive(pid)).toBe(false);
  run.proc.kill("SIGTERM");
  expect(await run.exit).not.toBe(0);
});

test("a missing real binary exits 127 and names it on stderr", async () => {
  const run = start(["/nonexistent/harness-binary"]);
  expect(await run.exit).toBe(127);
  expect(run.stderr()).toContain("failed to start /nonexistent/harness-binary");
});

test("waitGroupGone returns false while the group lives", async () => {
  const { messages, env } = await watched();
  const run = start([process.execPath, stub], env);
  const { pid } = JSON.parse(await run.firstLine) as { pid: number };
  await until(() => messages.length > 0);
  cleanup.push(() => signalGroup(pid, "SIGKILL"));
  expect(await waitGroupGone(pid, 150)).toBe(false);
});
