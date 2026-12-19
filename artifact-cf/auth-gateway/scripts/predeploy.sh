#!/usr/bin/env bash
# Pre-deploy step for auth-gateway: apply pending D1 migrations to AUTH_DB before the Worker deploys.
set -euo pipefail

pnpm exec wrangler d1 migrations apply AUTH_DB --remote -c "${DEPLOY_CONFIG:-wrangler.jsonc}"
