# Artifact service setup

Used by the main bundle. Run as the ordinary account that owns the artifacts, with Python 3.12+, uv, and Node and pnpm at the versions the release pins (apps use them to install, build and check).

## Install and provision

From a source checkout:

```sh
bash scripts/setup-artifacts.sh
export PATH="$PWD/artifact-service/.venv/bin:$PATH"
```

From a release, after the runbook has installed `battuta-artifacts`, with the private service environment loaded:

```sh
export PATH="$(uv tool dir --bin):$PATH"
battuta-artifact setup
```

Both apply pending Alembic migrations and never start or restart a service. Source setup installs locked dependencies; release setup uses the installed tool and needs no CLI sources.

Each app has its own `node_modules` (about 660 MB apparent), so plan disk space for every app. pnpm hard-links from its store: keep the store on the same filesystem as the artifact registry and the project folders.

## Configuration

Artifact commands do not load `.env.prod`, and a systemd environment override does not reach your terminal or bots. Set these wherever the commands run.

| Variable                                        | Needed by                            | Value                                                                                                                                                                                                                                                                                                                 |
| ----------------------------------------------- | ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `BATTUTA_PRIVATE_ARTIFACT_BASE_URL`             | setup                                | The private base URL.                                                                                                                                                                                                                                                                                                 |
| `BATTUTA_PUBLIC_ARTIFACT_BASE_URL`              | setup                                | `https://<domain>`, with no port, path, query or credentials.                                                                                                                                                                                                                                                         |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | public publishing                    | An API token with Workers Scripts edit, Workers Routes edit (zone scope), Workers custom domains edit and Zone read; DNS read for public static pages; Account → D1 → Edit for apps with `--database`; Workers R2 Storage Write (account) for apps with `--storage`, added by the owner before any live storage test. |
| `BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN`             | public publishing, public app builds | The token of a Cloudflare Web Analytics site with manual setup.                                                                                                                                                                                                                                                       |
| `BATTUTA_ARTIFACT_DB`                           | optional                             | If you override the default, use the same value for setup, CLI and service.                                                                                                                                                                                                                                           |

Apps with `--storage` need R2 enabled on the Cloudflare account, and the existing artifact token needs the R2 edit permission before any live storage test: on the token's permissions list it is **Workers R2 Storage Write** (account scope). It lets publish create the app's bucket and `--delete-data` empty and delete it. Whether it also covers deleting individual objects is a live check that has not been run. Nothing here changes a token or credential; the owner adds the permission.

Setup fails before migrating if either base URL is missing or invalid. It creates no Cloudflare configuration; public publishing changes the public Worker.

## Launch

For a foreground check from a source checkout:

```sh
battuta-artifact serve
```

It binds `127.0.0.1:8000`; `--port` picks another local test port, and there is no public-host option. Run one process per port: stop this one before enabling the background service.

The release runbook owns unit generation and approved activation. Source and macOS development use the foreground command or an operator-managed supervisor. Release units put the uv tool directory on PATH for all bot roles, and the source tmux launcher uses the source environment; standalone release sessions need the PATH export above. Restart bot sessions to pick up PATH changes only with approval. See [service operation](artifact-service.md#service-operation) for unit behaviour and diagnostics.

## Checks

```sh
node --version
pnpm --version
battuta-artifact list --json >/dev/null
curl -fsS http://127.0.0.1:8000/artifacts/ >/dev/null
```

Run the first three after provisioning, before any start; run the `curl` only after an approved start. Every command must exit zero. If any fails, stop and report: do not create registrations, open a tunnel or use a browser to recover. Tunnel, caching and access policy are deployment concerns outside this guide.
