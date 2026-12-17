import { test } from "node:test";
import assert from "node:assert/strict";
import {
  mkdtempSync,
  mkdirSync,
  copyFileSync,
  writeFileSync,
  readFileSync,
  existsSync,
  rmSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { renderConfig } from "./render-gdrive-gateway.mjs";

const valid = {
  GCP_ARTIFACT_PROJECT_NUMBER: "123456789",
  GCP_ARTIFACT_PROJECT_ID: "example-project",
  GDRIVE_ARTIFACT_ROOT_FOLDER_ID: "dummy-root",
};

test("validates configuration without exposing values", () => {
  for (const key of Object.keys(valid)) {
    assert.throws(
      () => renderConfig({ ...valid, [key]: "secret sentinel!" }),
      (error) => {
        assert.ok(!error.message.includes("secret sentinel"));
        return true;
      },
    );
    assert.throws(() => renderConfig({ ...valid, [key]: undefined }));
  }
  const config = renderConfig(valid);
  assert.equal(config.workers_dev, false);
  assert.equal(config.preview_urls, false);
  assert.ok(!JSON.stringify(config).includes(valid.GDRIVE_ARTIFACT_ROOT_FOLDER_ID));
});

test("CLI rejects invalid configuration and never overwrites existing output", () => {
  const dir = mkdtempSync(join(tmpdir(), "gateway-render-"));
  try {
    const scripts = join(dir, "scripts/packaging");
    const gateway = join(dir, "artifact-cf/gdrive-gateway");
    mkdirSync(scripts, { recursive: true });
    mkdirSync(gateway, { recursive: true });
    const script = join(scripts, "render-gdrive-gateway.mjs");
    copyFileSync(fileURLToPath(new URL("./render-gdrive-gateway.mjs", import.meta.url)), script);
    const output = join(gateway, "wrangler.jsonc");
    const run = (env) =>
      spawnSync(process.execPath, [script], { cwd: gateway, env, encoding: "utf8" });
    const invalid = run({ ...valid, GCP_ARTIFACT_PROJECT_NUMBER: "sentinel!" });
    assert.notEqual(invalid.status, 0);
    assert.ok(!invalid.stderr.includes("sentinel"));
    assert.ok(!existsSync(output));
    writeFileSync(output, "preserve");
    assert.notEqual(run(valid).status, 0);
    assert.equal(readFileSync(output, "utf8"), "preserve");
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
