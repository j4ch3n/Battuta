#!/usr/bin/env bash
# Run a Cloudflare Worker's optional pre-deploy hook, sync its required secrets, and deploy it.
# Usage: deploy-worker.sh <package-dir>. Secret values come from the environment and are never printed.
# `${NAME}` markers in wrangler.jsonc are filled from the environment into a temporary config used for the
# whole deploy. PUBLIC_DOMAIN defaults to the host of BATTUTA_PUBLIC_ARTIFACT_BASE_URL.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: deploy-worker.sh <package-dir>" >&2
  exit 2
fi

package_dir="$(cd "$1" && pwd)"
config="$package_dir/wrangler.jsonc"
if [[ ! -f "$config" ]]; then
  echo "Missing wrangler.jsonc in $package_dir" >&2
  exit 1
fi

if [[ -z "${PUBLIC_DOMAIN:-}" && -n "${BATTUTA_PUBLIC_ARTIFACT_BASE_URL:-}" ]]; then
  PUBLIC_DOMAIN="$(node -e 'console.log(new URL(process.argv[1]).hostname)' "$BATTUTA_PUBLIC_ARTIFACT_BASE_URL")"
  export PUBLIC_DOMAIN
fi

# Fill `${NAME}` markers from the environment. Prints the names of missing values and exits 3 if any.
deploy_config="$package_dir/wrangler.deploy.jsonc"
render_status=0
node -e '
  const fs = require("node:fs");
  const [source, target] = process.argv.slice(1);
  const missing = new Set();
  const text = fs.readFileSync(source, "utf8").replace(/\$\{([A-Z][A-Z0-9_]*)\}/g, (marker, name) => {
    const value = process.env[name];
    if (!value) { missing.add(name); return marker; }
    if (/["\\\n]/.test(value)) { console.error(`Invalid value for ${name}`); process.exit(4); }
    return value;
  });
  if (missing.size) { console.error(`Missing configuration values: ${[...missing].join(" ")}`); process.exit(3); }
  fs.writeFileSync(target, text);
' "$config" "$deploy_config" || render_status=$?
if (( render_status != 0 )); then
  rm -f "$deploy_config"
  exit 1
fi
trap 'rm -f "$deploy_config"' EXIT
export DEPLOY_CONFIG="$deploy_config"

# Parse JSONC (comments and trailing commas removed) and print each required secret name.
required_names="$(node -e '
  const fs = require("node:fs");
  const text = fs.readFileSync(process.argv[1], "utf8");
  const json = text.replace(
    /("(?:\\.|[^"\\])*")|\/\/[^\n]*|\/\*[\s\S]*?\*\/|,(?=\s*[}\]])/g,
    (match, string) => (string ? string : ""),
  );
  for (const name of JSON.parse(json).secrets?.required ?? []) console.log(name);
' "$deploy_config")"

missing=()
while IFS= read -r name; do
  [[ -n "$name" ]] || continue
  if [[ ! "$name" =~ ^[A-Z][A-Z0-9_]*$ ]]; then
    echo "Invalid required secret name in $config" >&2
    exit 1
  fi
  if [[ -z "${!name:-}" ]]; then
    missing+=("$name")
  fi
done <<<"$required_names"

if (( ${#missing[@]} > 0 )); then
  echo "Missing required secrets for $(basename "$package_dir"): ${missing[*]}" >&2
  exit 1
fi

cd "$package_dir"
# The hook runs first so its checks fail before any secret is written.
if [[ -f scripts/predeploy.sh ]]; then
  bash scripts/predeploy.sh
fi

while IFS= read -r name; do
  [[ -n "$name" ]] || continue
  printf '%s' "${!name}" | pnpm exec wrangler secret put "$name" -c "$deploy_config"
done <<<"$required_names"

pnpm exec wrangler deploy -c "$deploy_config"
