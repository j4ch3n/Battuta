#!/usr/bin/env bash
# Run a Cloudflare Worker's optional pre-deploy hook, sync its required secrets, and deploy it.
# Usage: deploy-worker.sh <package-dir>. Secret values come from the environment and are never printed.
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

# Parse JSONC (comments and trailing commas removed) and print each required secret name.
required_names="$(node -e '
  const fs = require("node:fs");
  const text = fs.readFileSync(process.argv[1], "utf8");
  const json = text.replace(
    /("(?:\\.|[^"\\])*")|\/\/[^\n]*|\/\*[\s\S]*?\*\/|,(?=\s*[}\]])/g,
    (match, string) => (string ? string : ""),
  );
  for (const name of JSON.parse(json).secrets?.required ?? []) console.log(name);
' "$config")"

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
  printf '%s' "${!name}" | pnpm exec wrangler secret put "$name"
done <<<"$required_names"

pnpm exec wrangler deploy
