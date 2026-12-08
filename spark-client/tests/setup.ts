import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

// Keep spark logs from tests out of the checkout's private runtime directory.
process.env.PI_CODING_AGENT_DIR = mkdtempSync(join(tmpdir(), "spark-test-"));
