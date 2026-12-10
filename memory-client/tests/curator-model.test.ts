import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { beforeEach, expect, test, vi } from "vitest";

const { spawn } = vi.hoisted(() => ({ spawn: vi.fn() }));
vi.mock("node:child_process", () => ({ spawn }));
import { runCurator } from "../curator-model.ts";

function child() {
  return Object.assign(new EventEmitter(), {
    stdout: new PassThrough(),
    stdin: new PassThrough(),
    kill: vi.fn(),
  });
}
beforeEach(() => spawn.mockReset());

test("runs the configured model and collects its response", async () => {
  const process = child();
  spawn.mockReturnValue(process);
  const promise = runCurator("model-name", '{"query":"hello"}', new AbortController().signal);
  process.stdout.write('{"items":[]}');
  process.emit("close", 0);
  expect(await promise).toBe('{"items":[]}');
  expect(spawn.mock.calls[0][1]).toContain("model-name");
});

test("kills the model process on cancellation", async () => {
  const process = child();
  spawn.mockReturnValue(process);
  const controller = new AbortController();
  const promise = runCurator("model", "{}", controller.signal);
  controller.abort();
  await expect(promise).rejects.toMatchObject({ name: "AbortError" });
  expect(process.kill).toHaveBeenCalledWith("SIGKILL");
  process.emit("close", null);
});

test("kills an oversized response", async () => {
  const process = child();
  spawn.mockReturnValue(process);
  const promise = runCurator("model", "{}", new AbortController().signal);
  process.stdout.write("x".repeat(32001));
  await expect(promise).rejects.toThrow();
  expect(process.kill).toHaveBeenCalledWith("SIGKILL");
  process.emit("close", null);
});
