# Antigravity setup

CoS and Manager run their default model, `antigravity-acp/gemini-4-neon`, through
`pi-agy-acp@0.2.4`. The extension uses the official Antigravity CLI (`agy`) and the
host's Google login, not a Gemini API key. It is installed by the normal CoS and Manager
setup because it is listed in each manifest's `[packages] pi`.

## Prerequisites

- The [Antigravity CLI](https://antigravity.google/docs/ide/extensions/acp/) 1.5.18 or
  later on the bot host's `PATH`.
- A Google account with Neon access, signed in by the host operator by running `agy`
  interactively. This is a private credential: keep it out of releases.

## First launch: refresh the model catalog

A fresh install has no `antigravity-acp` models until the catalog is refreshed, and
launchers pass `--model` on every start. Before each bot's first launch, start that bot's
agent with only this extension loaded (shown for CoS; repeat with `bots/manager-bot`):

```sh
pnpm --dir bots/cos-bot exec pi --approve --no-extensions --no-session \
  -e ./.pi/npm/node_modules/pi-agy-acp/index.ts
```

Run `/agy-acp refresh`, confirm `/model` lists `antigravity-acp/gemini-4-neon`, then exit
without sending a message. Refreshing does not call a model.

## Installation checks: no model calls

```sh
command -v agy && agy --version
test -f bots/cos-bot/.pi/npm/node_modules/pi-agy-acp/package.json
test -f bots/manager-bot/.pi/npm/node_modules/pi-agy-acp/package.json
```

For releases, inspect the installation. Missing output means setup is incomplete; stop
rather than starting the bots.

## Separate manual functional check

Start CoS and Manager and confirm Neon answers a short message and completes a harmless
tool call in each.

## Running CoS and Manager on one host

Concurrent Antigravity bots need separate `PI_AGY_HOME` directories. For every bot whose
manifest installs `pi-agy-acp`, setup and launch derive `PI_AGY_HOME` as
`<PI_CODING_AGENT_DIR>/antigravity-acp`, for example
`~/.battuta/pi-bots/cos-bot/.pi/antigravity-acp`. The derived value overrides any
`PI_AGY_HOME` in the env file or the inherited environment; do not set it there. Bots
without `pi-agy-acp` receive no `PI_AGY_HOME`.

A newly created bot home is not seeded with copied sign-in state, so a fresh derived home
needs its own sign-in:

```bash
agy acp --gemini-dir <derived-home> --app-data-dir agy --login
```

These flags appear in `agy acp --help`, and the first two are the ones the bridge uses,
but signing in through `--login` with this `--gemini-dir` pair has not been verified by a
real login. Existing CoS and Manager homes at these paths are in use by running bots;
leave them as they are, and do not re-run sign-in for them.

Rollout: the legacy systemd drop-ins
`~/.config/systemd/user/battuta-{cos,manager}.service.d/agy-home.conf` set the same paths
and become redundant. Remove them in a separate, operator-run step.

## Delegated runs and MCP servers

A worker's delegated Antigravity runs get the MCP servers listed in its `[harness] mcp` declaration.
Setup writes them to the worker's `.pi/harness-mcp.json`, and the Antigravity proxy sends them on each
ACP session. Antigravity's own global MCP configuration is not used for these runs, so the servers apply
to that worker's runs only. Antigravity sessions take no per-server timeout.
