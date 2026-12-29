import { startCaravan } from "./startup.ts";

try {
  const running = await startCaravan({ env: process.env });
  console.log(`Caravan listening on 127.0.0.1:${running.port}`);
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
}
