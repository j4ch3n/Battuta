import { Socket } from "node:net";
import type { TestContext } from "node:test";

export interface SocketGuard {
  /** Every TCP connect attempted in this test, as "host:port". */
  readonly attempted: string[];
  /** The attempts that were not allowed. Each was destroyed before any connection opened. */
  readonly refused: string[];
  /** Permits one more target, e.g. the test's own listener. */
  allow(target: string): void;
}

/**
 * Test-only guard on the socket layer. It records every TCP connect and refuses any target not in
 * the allowed set. Production code has no equivalent; this only proves where Caravan connects.
 */
export function guardSockets(t: TestContext, allowedTargets: readonly string[]): SocketGuard {
  const allowed = new Set(allowedTargets);
  const attempted: string[] = [];
  const refused: string[] = [];
  const original = Socket.prototype.connect;

  t.mock.method(Socket.prototype, "connect", function (this: Socket, ...args: unknown[]) {
    const target = targetOf(args);
    attempted.push(target);
    if (!allowed.has(target)) {
      refused.push(target);
      const socket = this;
      process.nextTick(() => socket.destroy(new Error(`socket guard refused ${target}`)));
      return this;
    }
    return original.apply(this, args as Parameters<typeof original>);
  });

  return {
    attempted,
    refused,
    allow: (target) => {
      allowed.add(target);
    },
  };
}

/** The "host:port" a connect call names, in the forms net.Socket.connect accepts. */
function targetOf(args: unknown[]): string {
  let first: unknown = args[0];
  if (Array.isArray(first)) {
    first = first[0];
  }
  if (typeof first === "object" && first !== null) {
    const options = first as { host?: string; port?: number };
    return `${options.host ?? "localhost"}:${options.port}`;
  }
  if (typeof first === "number") {
    return `${typeof args[1] === "string" ? args[1] : "localhost"}:${first}`;
  }
  return String(first);
}
