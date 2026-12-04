# Worker setup

Workers are ordinary interactive Pi processes using one worker role. Each instance
has independent private authentication, model selection, sessions, and an instance
lock. Setup never launches workers or grants execution authority.

## Source checkout

Prepare the shared source profile:

```sh
uv run --project scripts/bot_setup --locked battuta-bot-setup configure \
  --root . --role worker --env-file .env
```

The private environment needs `SUPABASE_URL` and `SUPABASE_SECRET_KEY`; optional
`BATTUTA_MEMORY_URL` is loopback. Workers need no Telegram credentials. The project
CLI independently needs `LINEAR_API_TOKEN`. The intended backend must already have
assignment migrations and its Edge Function; do not reset or deploy a database as
a setup check.

Source setup prepares instructions, native settings/MCP configuration, selected
skill references, and locked shared dependencies. Worker settings select the
assignment extension, native MCP/codemode, and pinned web access.

Choose a flat private instance:

```sh
worker="$HOME/.battuta/pi-bots/worker-1"
```

Configure each selected instance explicitly so its private MCP files are ready.
For a worker selected in `.env`:

```sh
uv run --project scripts/bot_setup --locked battuta-bot-setup configure \
  --root . --role worker --bot-dir "$worker" --env-file .env
```

This explicit source configuration preserves private preferences/custom resources;
it is not the release configuration mechanism. Extension code, dependencies and
skills remain shared with the checkout, not installed per private worker.
See [source worker preparation](bot-setup.md#source-worker-preparation) for
resource-copy and configuration mechanics.

## Local selection and tmux

Set `BATTUTA_WORKER_1_TYPE=coder` (or `researcher`) in the selected `.env` or `.env.prod`.
Use `BATTUTA_WORKER_2_TYPE=influencer` for a separate Android-capable worker.
Run the worker source configuration after selecting it, and provide an authorized
Android device with USB debugging and ADB on `PATH`. Pi-Droid uses
`ANDROID_SERIAL` to select a device when needed; Unicode input requires
ADBKeyboard. Launch stops before claiming work if ADB cannot select one
authorized, online device. Posting and replies require explicit assignment authority.
Each `BATTUTA_WORKER_<N>_TYPE` entry selects that instance and its manifest type;
no entries selects no workers. Positive indices may have gaps. `make dev` and
`make prod` give each selected worker its own labelled tmux pane, alongside the
other bots. Worker paths are `~/.battuta/pi-bots/worker-N`.
Reattaching does not duplicate processes or resize an existing session.

Only when the operator has approved execution:

```sh
bash scripts/bot_setup/run-worker.sh --bot-dir "$worker" --env-file .env
```

The launcher uses the shared instance lock and normal Pi UI, not a custom host.
It runs from the selected checkout worker profile while `PI_CODING_AGENT_DIR` selects
the intended private instance. Runtime state is not the project working directory.
The operator handles `/login` and `/model` within the intended private instance.
Never launch an additional authentication process beside a running instance or
copy another bot's authentication. Launch can immediately claim available work.

## Installed release

The release already contains generated worker instructions, compiled extensions,
and selected skills. Install-runtime installs dependencies in the installation.
All configured workers share the installed worker working directory; their
`PI_CODING_AGENT_DIR` values point at separate private `.pi/` directories.

`battuta-bot-setup configure-release --root DIR --env-file FILE --deployment main`
configures CoS/Manager and selected workers. `--deployment influencer` configures
exactly one selected influencer worker without CoS or Manager. It creates
missing configuration and reports existing files left untouched.
Unexpected custom executable resources stop setup rather than trigger a merge.

Production uses `battuta-worker@N.service`. Unit generation does not enable or
start workers. `journalctl --user -u battuta-worker@2.service -f` views the named
worker's service output, not an interactive Pi UI or a complete transcript.

Pi UI access requires an explicit bot name and foreground-maintenance intent.
Follow the release runbook's named-bot maintenance procedure. Never attach a
second process to an active instance. Detaching leaves Pi running; exit Pi
before a separately approved service restart.

## Non-launch validation

For source setup, check configuration and runtime entry points exist and run
`bash -n scripts/bot_setup/run-worker.sh`. For release setup, use installed
`battuta-packaging validate-bundle --root DIR` and inspect the configured private
MCP files without printing credentials. Missing files or invalid configuration
fail setup; do not launch Pi to diagnose them.

Human assignment acceptance and unfinished-claim recovery belong to
[worker operations](workers.md#manual-acceptance).
