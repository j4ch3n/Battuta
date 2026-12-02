// A test-only stand-in for a harness binary. `exit <code>` prints one line and exits with that code; with no
// arguments it prints its own pid and a grandchild's pid, then waits until it is killed.
import { spawn } from "node:child_process";

const [mode, code] = process.argv.slice(2);
if (mode === "exit") {
  process.stdout.write("stub output\n");
  process.exit(Number(code));
}
const grandchild = spawn(process.execPath, ["-e", "setInterval(() => {}, 1000)"], {
  stdio: "ignore",
});
process.stdout.write(`${JSON.stringify({ pid: process.pid, grandchild: grandchild.pid })}\n`);
setInterval(() => {}, 1000);
