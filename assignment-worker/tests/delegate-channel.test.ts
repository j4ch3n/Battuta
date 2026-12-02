import { promises as fs } from "node:fs";
import { connect } from "node:net";
import { PassThrough } from "node:stream";
import { afterEach, expect, test, vi } from "vitest";
import {
  connectChannel,
  openChannel,
  readLines,
  type ChannelServer,
  type ProxyMessage,
} from "../delegate-channel.ts";

let server: ChannelServer | undefined;
afterEach(async () => {
  await server?.close();
  server = undefined;
});

async function open() {
  const messages: [string, ProxyMessage][] = [];
  const onDisconnect = vi.fn();
  server = await openChannel({
    onMessage: (token, message) => messages.push([token, message]),
    onDisconnect,
  });
  return { server, messages, onDisconnect };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

test("a proxy with an allowed token exchanges messages both ways", async () => {
  const { server, messages } = await open();
  server.allow("token-1");
  const client = await connectChannel(server.path, "token-1");
  const received: unknown[] = [];
  client.onMessage((message) => received.push(message));
  client.send({ type: "started", sessionId: "s-1" });
  await settle();
  expect(server.send("token-1", { type: "guide", text: "use the work folder" })).toBe(true);
  await settle();
  expect(messages).toEqual([["token-1", { type: "started", sessionId: "s-1" }]]);
  expect(received).toEqual([{ type: "guide", text: "use the work folder" }]);
  client.close();
});

test("two tokens are live at once and messages carry their token", async () => {
  const { server, messages } = await open();
  server.allow("token-1");
  server.allow("token-2");
  const one = await connectChannel(server.path, "token-1");
  const two = await connectChannel(server.path, "token-2");
  await settle();
  one.send({ type: "started", sessionId: "s-1" });
  two.send({ type: "started", sessionId: "s-2" });
  await settle();
  expect(messages).toEqual(
    expect.arrayContaining([
      ["token-1", { type: "started", sessionId: "s-1" }],
      ["token-2", { type: "started", sessionId: "s-2" }],
    ]),
  );
  one.close();
  two.close();
});

test("send reaches only the named token's latest socket", async () => {
  const { server } = await open();
  server.allow("token-1");
  server.allow("token-2");
  const older = await connectChannel(server.path, "token-1");
  const newer = await connectChannel(server.path, "token-1");
  const other = await connectChannel(server.path, "token-2");
  const got = { older: [] as unknown[], newer: [] as unknown[], other: [] as unknown[] };
  older.onMessage((m) => got.older.push(m));
  newer.onMessage((m) => got.newer.push(m));
  other.onMessage((m) => got.other.push(m));
  await settle();
  expect(server.send("token-1", { type: "stop" })).toBe(true);
  await settle();
  expect(got).toEqual({ older: [], newer: [{ type: "stop" }], other: [] });
  for (const client of [older, newer, other]) client.close();
});

test("an older socket closing does not drop the newer one", async () => {
  const { server, onDisconnect } = await open();
  server.allow("token-1");
  const older = await connectChannel(server.path, "token-1");
  await settle();
  const newer = await connectChannel(server.path, "token-1");
  await settle();
  older.close();
  await settle();
  expect(onDisconnect).not.toHaveBeenCalled();
  expect(server.send("token-1", { type: "stop" })).toBe(true);
  newer.close();
});

test("revoke drops that token's socket and keeps the other", async () => {
  const { server, messages } = await open();
  server.allow("token-1");
  server.allow("token-2");
  const one = await connectChannel(server.path, "token-1");
  const two = await connectChannel(server.path, "token-2");
  const oneClosed = new Promise<void>((resolve) => one.onClose(resolve));
  await settle();
  server.revoke("token-1");
  await oneClosed;
  expect(server.send("token-1", { type: "stop" })).toBe(false);
  expect(server.send("token-2", { type: "stop" })).toBe(true);
  const late = await connectChannel(server.path, "token-1");
  const lateClosed = new Promise<void>((resolve) => late.onClose(resolve));
  late.send({ type: "started", sessionId: "late" });
  await lateClosed;
  expect(messages).toEqual([]);
  two.close();
});

test("a wrong token is disconnected and its messages never reach the worker", async () => {
  const { server, messages } = await open();
  server.allow("token-1");
  const client = await connectChannel(server.path, "wrong");
  const closed = new Promise<void>((resolve) => client.onClose(resolve));
  client.send({ type: "started", sessionId: "s-1" });
  await closed;
  expect(messages).toEqual([]);
  expect(server.send("token-1", { type: "stop" })).toBe(false);
});

test("the socket file is mode 0600 and is removed on close", async () => {
  const { server } = await open();
  expect((await fs.stat(server.path)).mode & 0o777).toBe(0o600);
  await server.close();
  await expect(fs.stat(server.path)).rejects.toThrow();
});

test("onDisconnect names the token whose proxy closed", async () => {
  const { server, onDisconnect } = await open();
  server.allow("token-1");
  const client = await connectChannel(server.path, "token-1");
  await settle();
  client.close();
  await settle();
  expect(onDisconnect).toHaveBeenCalledExactlyOnceWith("token-1");
});

test("the client sees onClose when the server closes", async () => {
  const { server } = await open();
  server.allow("token-1");
  const client = await connectChannel(server.path, "token-1");
  const closed = new Promise<void>((resolve) => client.onClose(resolve));
  await settle();
  await server.close();
  await closed;
});

test("malformed lines and a connection that never says hello are ignored", async () => {
  const { server, messages } = await open();
  server.allow("token-1");
  const raw = connect(server.path);
  await new Promise((resolve) => raw.once("connect", resolve));
  raw.write("not json\n");
  raw.write(`${JSON.stringify({ type: "started", sessionId: "x" })}\n`);
  await settle();
  expect(messages).toEqual([]);
  raw.destroy();
});

// Linux reports a peer that closes with unread data as ECONNRESET on the socket; the line reader must not
// re-throw it, or the worker or proxy process crashes.
test("a read error on the socket does not escape the line reader", () => {
  const socket = new PassThrough();
  socket.on("error", () => {});
  readLines(socket as never, () => {});
  expect(() => socket.emit("error", new Error("read ECONNRESET"))).not.toThrow();
});

test("a launcher connection never becomes the token's send target, whichever order it says hello in", async () => {
  const { server, messages, onDisconnect } = await open();
  server.allow("token-1");
  const proxy = await connectChannel(server.path, "token-1");
  const got: unknown[] = [];
  proxy.onMessage((m) => got.push(m));
  await settle();
  const launcher = await connectChannel(server.path, "token-1", "launcher");
  launcher.send({ type: "launched", pgid: 4242 });
  await settle();
  expect(server.send("token-1", { type: "stop" })).toBe(true);
  await settle();
  expect(got).toEqual([{ type: "stop" }]);
  launcher.close();
  await settle();
  expect(messages).toEqual([["token-1", { type: "launched", pgid: 4242 }]]);
  expect(onDisconnect).not.toHaveBeenCalled();
  proxy.close();
});
