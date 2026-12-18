# Artifact service setup

Used by the main bundle. Run as the ordinary account that owns the artifacts. Requires Python 3.12+, uv, and Node and pnpm at the versions the release pins (apps use them to install, build and check). Do not run a second process on the same port. Setup creates no Cloudflare configuration; public publishing changes the public Worker.

## Install and provision

From a source checkout:

```sh
bash scripts/setup-artifacts.sh
export PATH="$PWD/artifact-service/.venv/bin:$PATH"
```

For a release, the runbook must already have installed `battuta-artifacts`.
Load the private service environment before provisioning:

```sh
export PATH="$(uv tool dir --bin):$PATH"
battuta-artifact setup
```

Both paths apply pending Alembic migrations without starting or restarting a
service. Source setup installs locked dependencies; release provisioning uses
the installed tool and needs no CLI sources in the archive.

Setup requires `BATTUTA_PRIVATE_ARTIFACT_BASE_URL` (the private base URL) and
`BATTUTA_PUBLIC_ARTIFACT_BASE_URL` (`https://<domain>`, no port, path, query or
credentials). It fails before migrating if either is missing or invalid. Public
publishing additionally needs `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` and
`BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN`, which building a public app also needs. The
API token needs Workers Scripts edit, Workers Routes edit (zone scope), Workers
custom domains edit and Zone read permissions. Public static pages also read DNS
records during sync.

The RUM token is the token of one Cloudflare Web Analytics site with manual
setup; static pages and apps both report to it, and each artifact appears under
its own hostname.

Each app has its own `node_modules`, about 660 MB apparent. pnpm hard-links from
its store, so keep the store on the same filesystem as the artifact registry and
the project folders. Plan disk space for every app, not only one.

Use the same `BATTUTA_ARTIFACT_DB` value across setup, CLI, and service if overriding the default. A systemd environment override is not automatically inherited by your terminal or bots. Artifact commands do not load `.env.prod` themselves.

## Launch

For a foreground source-checkout check:

```sh
battuta-artifact serve
```

The default binding is `127.0.0.1:8000`; `--port` permits an alternative local test port. There is no public-host binding option. Stop this foreground process before enabling the background service.

Release unit generation and approved activation belong to the release runbook.
Source/macOS development uses the foreground command or an operator-managed
supervisor. See [service operation](artifact-service.md#service-operation) for
unit behavior and diagnostics.

Release user units include the uv tool directory on PATH for all bot roles; the
source tmux launcher uses the source artifact environment. Restart existing bot
sessions only with approval to pick up PATH changes. Standalone release sessions
need the uv tool PATH export above.

## Checks

```sh
node --version
pnpm --version
battuta-artifact list --json >/dev/null
curl -fsS http://127.0.0.1:8000/artifacts/ >/dev/null
```

The first three commands are pre-start checks after provisioning; run the `curl`
only after an approved start. Every command must exit zero. Stop and report if either fails; do not create registrations,
open a tunnel, or use a browser to recover setup validation. Tunnel, caching,
and access policy are deployment concerns outside this setup guide.
