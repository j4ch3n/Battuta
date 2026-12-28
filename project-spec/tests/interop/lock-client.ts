// TypeScript side of the lock interop test: takes the specs lock through the real store withLock.
//
//   hold <specs> [seconds]   print READY once held; release after <seconds>, or on stdin data/EOF when omitted
//   wait <specs> <go_ms> <id> <log> <hold_ms>
//                            take the lock at wall-clock <go_ms>, log enter/exit/refused lines, hold <hold_ms>
import { appendFileSync } from "node:fs";
import { withLock } from "../../store/transactions.ts";

const [command, specs, ...rest] = process.argv.slice(2);
const project = { specs: specs };
setTimeout(() => process.exit(3), 120_000).unref(); // a leaked helper must not outlive the test run

if (command === "hold") {
  await withLock(project, async () => {
    console.log(`READY ${Date.now()}`);
    if (rest[0] === undefined)
      await new Promise((resolve) => process.stdin.once("data", resolve).once("end", resolve));
    else await new Promise((resolve) => setTimeout(resolve, Number(rest[0]) * 1000));
    console.log(`RELEASING ${Date.now()}`);
  });
} else {
  const [go, id, log, holdMs] = rest;
  console.log("READY");
  while (Date.now() < Number(go)) await new Promise((resolve) => setTimeout(resolve, 0));
  try {
    await withLock(project, async () => {
      appendFileSync(log, `enter ${id} ${Date.now()}\n`);
      await new Promise((resolve) => setTimeout(resolve, Number(holdMs)));
      appendFileSync(log, `exit ${id} ${Date.now()}\n`);
    });
  } catch (error) {
    appendFileSync(log, `refused ${id} ${Date.now()} ${(error as Error).message}\n`);
  }
}
