import { createServer } from "node:net";
import { expect, it } from "vitest";
import { startSparkLocalApi } from "../local-api.ts";

it("reports a busy Spark port with an actionable message", async () => {
  const blocker = createServer();
  await new Promise<void>((resolve) => blocker.listen(0, "127.0.0.1", resolve));
  const port = (blocker.address() as { port: number }).port;
  try {
    await expect(
      startSparkLocalApi({
        port,
        token: "test",
        snapshot: () => {
          throw new Error("not reached");
        },
        ack: () => {},
        trigger: async () => {},
      }),
    ).rejects.toThrow(`Spark API port ${port} is already in use`);
  } finally {
    await new Promise<void>((resolve) => blocker.close(() => resolve()));
  }
});
