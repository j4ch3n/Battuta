# Cloudflare Worker release

Shared gateway Workers are released manually with the **Deploy Cloudflare Worker**
workflow (`.github/workflows/deploy-cloudflare-worker.yml`). Merging code does not
deploy them. Each Worker's own prerequisites and acceptance checks live in its guide:
[Google Drive gateway](gdrive-gateway.md) and [Auth gateway](auth-gateway.md).

## Options

| Option           | Packages, in deploy order                                    | GitHub environment          |
| ---------------- | ------------------------------------------------------------ | --------------------------- |
| `gdrive-gateway` | `artifact-cf/gdrive-gateway`                                 | `gdrive-gateway-production` |
| `auth`           | `artifact-cf/auth-gateway`, then `artifact-cf/auth-callback` | `auth-production`           |

Every option uses the same concurrency group, so Worker releases run one at a time.

## Release procedure

1. Complete the owner prerequisites in the option's guide and protect its GitHub
   environment (`main` only, required reviewer).
2. Dispatch **Deploy Cloudflare Worker** on `main` and choose the option. The
   workflow captures the dispatch SHA; there is no revision input.
3. The verify job installs each package with its frozen lockfile, generates types,
   runs its Vitest suite and type checks, and dry-runs the deployment with the test
   configuration. No secrets are available to this job.
4. After approval, the deploy job checks that `main` still points at the dispatch
   SHA. If it moved, start a new dispatch instead of rerunning this one.
5. For each package in order, `scripts/cloudflare/deploy-worker.sh` runs the optional
   `scripts/predeploy.sh`, syncs the package's secrets, and deploys with `wrangler deploy`.

Main can still advance between the SHA check and the deployment; coordinate merges
during the release window.

## Secrets and packages

- The names each package needs come from `secrets.required` in its `wrangler.jsonc`.
  The deploy script reads that list, fails before changing anything if a value is
  missing, and pipes each value to `wrangler secret put`. It never prints values.
- The environment supplies only its own secrets; the workflow passes every known
  name and the empty ones are ignored.
- Deployment values stay out of the repository. A `${NAME}` marker in a package's
  `wrangler.jsonc` is filled from the environment into a temporary
  `wrangler.deploy.jsonc` used for the whole deploy and then removed. A missing value
  stops the release before anything changes. `PUBLIC_DOMAIN` defaults to the host of
  `BATTUTA_PUBLIC_ARTIFACT_BASE_URL`. The workflow passes these from the environment's
  variables (`vars`), not its secrets.
- A package's `scripts/predeploy.sh` runs before any of its secrets are written.
  `gdrive-gateway` checks its root folder ID format; `auth-gateway` applies pending D1
  migrations to `AUTH_DB`. A failing hook stops the release before secrets change.

## Local development

Packages read secrets from their gitignored `.dev.vars`; see each package's guide.
Never commit credentials, rendered configuration, or secret values.
