import { realpathSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

export function renderConfig(env) {
  const number = env.GCP_ARTIFACT_PROJECT_NUMBER;
  const project = env.GCP_ARTIFACT_PROJECT_ID;
  const root = env.GDRIVE_ARTIFACT_ROOT_FOLDER_ID;
  if (
    typeof number !== "string" ||
    !/^[0-9]+$/.test(number) ||
    typeof project !== "string" ||
    !/^[a-z][a-z0-9-]{4,28}[a-z0-9]$/.test(project) ||
    typeof root !== "string" ||
    !/^[A-Za-z0-9_-]+$/.test(root)
  ) {
    throw new Error("Invalid gateway configuration");
  }
  return {
    name: "gdrive-gateway",
    main: "src/index.ts",
    compatibility_date: "2026-12-16",
    workers_dev: false,
    preview_urls: false,
    federated_credentials: [
      {
        binding: "GOOGLE_DRIVE",
        provider: "gcp",
        workload_identity_provider: `projects/${number}/locations/global/workloadIdentityPools/workers/providers/cloudflare`,
        service_account: `gdrive-gateway@${project}.iam.gserviceaccount.com`,
        scopes: ["https://www.googleapis.com/auth/drive"],
      },
    ],
  };
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    if (
      resolve(process.cwd()) !==
      fileURLToPath(new URL("../../artifact-cf/gdrive-gateway/", import.meta.url)).replace(
        /\/$/,
        "",
      )
    ) {
      throw new Error("Wrong working directory");
    }
    const config = renderConfig(process.env);
    writeFileSync("wrangler.jsonc", JSON.stringify(config, null, 2) + "\n", {
      flag: "wx",
      mode: 0o600,
    });
  } catch {
    console.error("Unable to render gateway configuration");
    process.exitCode = 1;
  }
}
