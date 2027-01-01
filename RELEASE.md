# Battuta release setup

Battuta installation on **AArch64** as the ordinary bot user: **Oracle Linux 9**
(platform `oracle-ampere`, main bundle) or **Raspberry Pi OS 13 / Debian trixie**
(platform `raspberry-pi`, influencer bundle). nvm and uv must already be configured. Do not install them, replace system
Python, or run Battuta with sudo. Remote Supabase migrations and Edge Functions
must already be provisioned separately.

Stop on any failed command or incompatible existing configuration. Never print
credentials, invent repairs, copy another deployment, or start bots to validate
setup. Authentication, model selection, bot messages, and actual work belong to
human acceptance, not agent-run setup checks.

## Choose the installation bundle

Ask the owner which bundle to set up if not specified. Each bundle has its own
platform archive and install instructions: main uses `oracle-ampere`, influencer uses
`raspberry-pi`. Each bundle installs only its wheels: main needs all eleven tool wheels, and
influencer omits `battuta-artifacts`, `battuta-memory`, `battuta-studio`, `battuta-doc`, `battuta-location`, `battuta-herald`, `battuta-colab`, `battuta-marketing`, `battuta-redact`, `herald-drills.zip`, and the NotebookLM, LiteLLM and Caravan services. The bundle controls private
configuration and generated services, not the files included in the archive. Only the main archive includes the Caravan link reader; the influencer archive has no Caravan files.

| Bundle             | `deployment` | Configured bots                                         | Services to activate after approval                                                                                           | Setup validation                                                                           |
| ------------------ | ------------ | ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ |
| Main machine       | `main`       | CoS, Manager, selected coder, researcher and ML workers | LiteLLM, memory, artifacts, studio, documents, location, herald, Colab machine tools, Caravan, CoS, Manager, selected workers | Bundle validation, private configuration and named service status                          |
| Influencer machine | `influencer` | Exactly one influencer worker                           | selected worker                                                                                                               | Bundle validation, worker private configuration, ADB availability and named service status |

Set both `deployment` and `platform` in the trusted shell before continuing:
`deployment=main platform=oracle-ampere` or
`deployment=influencer platform=raspberry-pi`. Keep the bootstrap's values if
already set. Pass the same deployment to configuration and service generation.
Do not infer a selection or activate services from another bundle. Existing
services are not removed, disabled or stopped by choosing a bundle.

## Layout and ownership

```text
~/battuta/                             # Release parent in the bot user's home
  latest/                              # <install-path>: the active release, always this path
  vX.Y.Z/                              # Previous releases, renamed by tag on upgrade

<install-path>/bots/
  release.json                         # Tag, versions and role selections
  cos-bot/                             # Generated AGENTS.md, .pi/skills and extensions
  manager-bot/
  worker-coder/                        # Worker type profiles
  worker-researcher/
  worker-influencer/                   # Influencer worker profile
<install-path>/battuta-caravan/        # Caravan link reader: source and locked production dependencies
<install-path>/config/battuta-caravan.yaml  # Caravan site map

~/.battuta/
  .env.prod                            # Operator credentials/configuration
  .env.caravan                         # Caravan outbound proxy only (main; mode 0600)
  .env.marketer                        # Marketing service only (mode 0600), read by battuta-marketing
  pi-bots/
    cos-bot/.pi/                       # Private settings/auth/models/sessions
    manager-bot/.pi/
    worker-1/.pi/
    worker-2/.pi/
```

The `bots/` directory contains compiled JavaScript, generated instructions,
complete per-role skills, resources, notices, and dependency manifests/lockfiles.
JavaScript dependencies and Pi packages are installed **inside the installation**.
Python servers/CLIs are separate wheels installed into uv-managed environments.

Existing private configuration, Herald database/drill state, and dream files are left untouched.
Setup creates missing files and summarizes created and untouched destinations.
Existing settings also skip browser configuration; review skipped steps before
launch. Unexpected private resources, instructions, symlinks, or malformed
settings stop setup for an owner decision.

Setup-created CoS and worker settings include browser configuration. Browser profiles
live under each bot's `.pi/browser-research/`, not inside the installation.
Manager receives no browser configuration. Battuta does not provision global Pi
settings; the browser extension's lower-priority global fallback is documented in
its setup guide below.

Everything under the installation is replaceable. It must be empty for extraction;
setup never clears it automatically. Never clear `~/.battuta` or service data.
Replacement requires stopping affected services and explicit owner approval; this
guide does not migrate deployments or provide database rollback.

To upgrade, after owner approval, stop the services and rename the active
release to its own tag, then continue from step 1 with the same `install_path`:

```bash
set -euo pipefail
install_path="$HOME/battuta/latest"
previous="$(uv run --no-project --python 3.12 python -c 'import json,sys; print(json.load(open(sys.argv[1]))["tag"])' "$install_path/bots/release.json")"
[[ "$previous" =~ ^v[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.-]*$ ]] || { printf 'STOP: unexpected release tag.\n' >&2; exit 1; }
test ! -e "${install_path%/latest}/$previous"
systemctl --user stop 'battuta-*.service'
mv "$install_path" "${install_path%/latest}/$previous"
```

To roll back, stop the services, rename the new `latest` to its tag the same way,
and rename the previous tag directory back to `latest`.

**The active release is always `~/battuta/latest`.** Pi continues a bot's session
only from the same working directory (`<install-path>/bots/<profile>`), and CoS's
Telegram connection is bound to that directory and session.
A different path starts fresh sessions, so CoS must be reconnected with
`/telegram-connect` from the Pi UI. Symlinks do not help: the working directory
resolves to the link target. Private state under `~/.battuta`, including
`.pi/telegram.json` and `.pi/tmp/pi-telegram/`, is preserved either way.

## 1. Check prerequisites and download

Use Bash with shell tracing disabled. The bot user needs `curl`, `sha256sum`,
`script`, working systemd user services, and tmux for requested UI maintenance.
The OS native libraries include `libstdc++`, `libatomic`, and `libgomp`; have the
administrator supply missing OS packages rather than changing system packages
during agent-run checks.

```bash
set -euo pipefail
case "${deployment:-}" in main|influencer) ;; *) printf 'STOP: choose a bundle first.\n' >&2; exit 1 ;; esac
case "${platform:-}" in oracle-ampere|raspberry-pi) ;; *) printf 'STOP: set platform from the instructions.\n' >&2; exit 1 ;; esac
source /etc/os-release
case "$platform" in
  oracle-ampere) test "$ID" = ol && test "${VERSION_ID%%.*}" = 9 ;;
  raspberry-pi) test "$ID" = debian && test "${VERSION_ID%%.*}" = 13 ;;
esac
test "$(uname -m)" = aarch64
test "$(getconf LONG_BIT)" = 64
command -v uv curl sha256sum script systemctl tmux
test -s "${NVM_DIR:-$HOME/.nvm}/nvm.sh"
systemctl --user status >/dev/null
```

Every check must succeed. The release requires managed Python 3.12 and the exact
Node/pnpm versions declared in `bots/release.json`. Main also needs `node` and
`pnpm` on the PATH of the bots that run `battuta-artifact`, because app
builds and publishes run them. GitHub, PyPI, npm, and Node download access are needed; there is no offline
dependency bundle.
For the influencer bundle, also run `command -v adb`; the owner must provide an
authorized Android device with USB debugging, and configure `ANDROID_SERIAL` when
needed. Unicode input requires ADBKeyboard. Device readiness is checked on launch,
not by starting a bot during setup.

Download these assets from the selected GitHub Release into a separate download
directory, not the installation. If you followed the rendered release instructions,
keep using that download directory and its verified assets:

- `battuta-vX.Y.Z-<platform>-arm64.tar.gz` and its `.sha256`, for your platform.
- Wheels for your bundle (filenames use underscores): `battuta-project`, `battuta-bot-setup`,
  and `battuta-packaging`; main also needs `battuta-artifacts`, `battuta-memory`, `battuta-studio`, `battuta-doc`, `battuta-location`, `battuta-herald`, `battuta-colab`, and `battuta-marketing`.
  Main also downloads `battuta-redact`, a library wheel with no command; `battuta-herald` and `battuta-artifacts` install it automatically as a dependency, so do not install it as a tool.
- Main also needs the pinned upstream NotebookLM tool, which is not a Battuta wheel; see [NotebookLM setup](docs/notebooklm-setup.md).
- Main also needs the pinned upstream LiteLLM proxy tool, which is not a Battuta wheel; see [LiteLLM setup](docs/litellm-setup.md).
- Main also needs the Google Colab CLI `0.8.1` (installed with `keyrings.cryptfile==1.3.9` as an extra), which is not a Battuta wheel, and the owner's Colab sign-in and keys; see [Colab machine tools setup](docs/colab-service-setup.md).
- `herald-drills.zip` and `herald-drills.zip.sha256` (main bundle only).
- `python-tools-version.txt` and `python-tools-SHA256SUMS`.

Set the real tag and platform. `install_path` is always `~/battuta/latest`, owned
by the bot user. For an upgrade, rename `latest` as described above first.
`latest` must not exist yet, and service generation rejects paths with spaces or
systemd special characters. From the download directory:

```bash
version=vX.Y.Z
platform=oracle-ampere # raspberry-pi for the influencer bundle
archive="battuta-$version-$platform-arm64.tar.gz"
install_path="$HOME/battuta/latest"
sha256sum -c "$archive.sha256"
if [[ "${deployment:-}" == main ]]; then
  sha256sum -c herald-drills.zip.sha256
fi
sha256sum -c python-tools-SHA256SUMS
tool_version="$(cat python-tools-version.txt)"
```

All checksum checks must report `OK` for every asset. If the rendered instructions
already verified these unchanged assets and installed the selected Python tools,
retain their variables and continue at step 3 after checking host prerequisites.
Never extract or install an unverified download.

## 2. Install self-describing Python wheels

Each wheel carries exact runtime dependency pins in standard `Requires-Dist`
metadata. Internal Battuta dependencies point to wheels from the **same release**.
Third-party dependencies that publish no wheel (commit-pinned git sources or
source-only packages) are built once at release time into pure-Python wheels on the
same release and pinned by SHA-256 digest.
uv reads that metadata automatically; there are no separate constraint files,
source installations, or `--with` arguments.
This wheel-only rule applies to Battuta tools. The main bundle's separate Colab
CLI install reuses a compatible uv tool environment, or permits building its
source-only keyring dependency on a fresh host. Follow the rendered instructions
for that install; do not replace an incompatible existing environment blindly.

```bash
case "$deployment" in
  main) packages="battuta-project battuta-artifacts battuta-memory battuta-studio battuta-doc battuta-location battuta-herald battuta-colab battuta-marketing battuta-bot-setup battuta-packaging" ;;
  influencer) packages="battuta-project battuta-bot-setup battuta-packaging" ;;
esac
for package in $packages; do
  wheel="${package//-/_}-$tool_version-py3-none-any.whl"
  uv tool install --managed-python --python 3.12 --no-build "./$wheel"
done
export PATH="$(uv tool dir --bin):$PATH"
command -v battuta-project >/dev/null
for package in ${packages/battuta-project /}; do
  "${package/battuta-artifacts/battuta-artifact}" --help >/dev/null
done
```

All commands must succeed. `battuta-project` needs `LINEAR_API_TOKEN` even for
`--help`, so it is only located here and run in step 4 after loading the private
environment. A direct wheel URL also works with
`uv tool install --managed-python --python 3.12 "<wheel-url>"`; the procedure above
additionally verifies the downloaded top-level wheel checksums and refuses native
source compilation. Pins are not a dependency hash lock or an offline wheelhouse.

Each listed wheel needs its own tool installation so its CLI command is exposed.
An internal dependency inside another tool's environment does not expose its CLI,
so `battuta-project` must be installed even though `battuta-artifacts` depends on it.
`battuta-bot-setup` is used for configuration and `battuta-packaging` by generated services.
Project registrations live under `~/.battuta/projects`. Initializing a project
from GitHub also requires Git and the GitHub CLI (`gh`), authenticated as the bot
user with access to the intended repository. Name-only initialization needs neither.
Generated services include the uv tool directory on `PATH`; ensure custom Git and
`gh` locations are also available to services when needed.

## 3. Extract bots and install JavaScript dependencies

```bash
battuta-packaging extract-bots \
  --archive "$archive" --root "$install_path"
node_version="$(uv run --no-project --python 3.12 python -c 'import json,sys; print(json.load(open(sys.argv[1]))["node"])' "$install_path/bots/release.json")"
package_manager="$(uv run --no-project --python 3.12 python -c 'import json,sys; print(json.load(open(sys.argv[1]))["packageManager"])' "$install_path/bots/release.json")"
source "${NVM_DIR:-$HOME/.nvm}/nvm.sh"
nvm install "$node_version"
nvm use "$node_version"
node="$(command -v node)"
npm install --global "$package_manager"
battuta-packaging install-runtime --root "$install_path" --node "$node"
battuta-packaging validate-bundle --root "$install_path"
```

Extraction refuses nonempty/symlink destinations, archive traversal, links, and
special files. Dependency installation, including the main bundle's Caravan reader (frozen production lockfile), uses exact
Pi package versions. It does not launch a bot or install packages into private
agent directories. Ordinary bot startup rejects incomplete installation or missing
and mismatched Pi packages; rerun `install-runtime` before proceeding. Pi runs with
`--offline` to disable startup downloads and update checks, not provider requests.

Expected: validation succeeds; all compiled entry points and selected skills exist.
The selected absolute Node executable is recorded in `bots/runtime.json`. Services
use it explicitly, not the user's interactive nvm default or shell startup files.

## 4. Create private configuration

The private environment is always `~/.battuta/.env.prod`; do not ask the owner
where it is. Shell variables may not persist between agent commands, so every
block below sets `env_file` itself. Check the file only with `test`; never `cat`,
`grep`, trace, or otherwise print or inspect its values.

```bash
umask 077
mkdir -p "$HOME/.battuta"
env_file="$HOME/.battuta/.env.prod"
if [[ -L "$env_file" ]]; then
  printf 'STOP: private environment must not be a symlink.\n' >&2
  exit 1
fi
if [[ -f "$env_file" ]]; then
  printf 'Using existing %s\n' "$env_file"
else
  battuta-bot-setup env-example > "$env_file"
  printf 'Created %s; the owner must fill it before continuing.\n' "$env_file"
fi
chmod 600 "$env_file"
```

If the file already existed, continue without asking for it. Otherwise have the
owner fill credentials in a private editor, never chat: both bundles need
the Supabase URL and secret key. The main bundle also needs the CoS Telegram token
and allowed user ID, Linear token, and `SPARK_LOCAL_TOKEN` (a shared secret, see
[Spark setup](docs/spark.md)). Confirm the intended
remote backend. Use literal shell-compatible values, quoted when needed; do not
use command substitution or variable expansion. Keep optional service overrides
here too.

For owner-facing project notes on `main`, set the optional `OBSIDIAN_FOLDER` to the
absolute path of an Obsidian vault the host already syncs. The release neither
installs Obsidian nor configures sync; CoS and Manager only edit files in each
project's bound folder.

For `main`, select instances with `BATTUTA_WORKER_1_TYPE=coder` or `researcher` and additional
numbered entries as needed; no entries selects no workers. For `influencer`, set
exactly one entry, for example `BATTUTA_WORKER_1_TYPE=influencer`. Each type is a
`bots/worker-<type>` profile; invalid selections fail before launch. See [worker types](docs/bot-setup.md#worker-types).
Changes require a restart, not live autoscaling.

For `main` only, stop CoS and Herald before configuration. Configuration reconciles the
system-owned Herald jobs (`battuta-memory-dream` and `battuta-cos-stance-weekly`). The
dream runs in a Claude Code worker on the memory service host, so `claude` must be
installed and signed in for the service user. Studio image generation and Herald drills that call the Decision API go through the LiteLLM proxy: create `~/.battuta/.env.litellm` with the upstream keys, and set the same `LITELLM_MASTER_KEY` in `.env.prod`. Never put upstream model keys in `.env.prod` ([LiteLLM setup](docs/litellm-setup.md)).
Coder and researcher workers delegate to both `claude` and `agy`, so both must be on `PATH` and
signed in for the service user (`agy acp --login` for Antigravity; see
[harness setup](docs/harness-setup.md)).
Manager merges routine pull requests with `gh`, so for `main` it must be signed in as the
service user to an account with merge rights on managed repositories. Configuration stops if
`gh auth status` fails.

For `main`, the Caravan link reader sends X and YouTube links through an owner-supplied outbound proxy. Create `~/.battuta/.env.caravan` from `battuta-caravan/.env.example` with mode 0600 (for example under `umask 077`) and put its `BATTUTA_CARAVAN_PROXY_URL` value only there, never in `.env.prod`, which run-bot passes to every bot. Service generation stops until that file exists with mode 0600, and never changes its mode. Caravan has no direct fallback, so while the proxy is down, X and YouTube links fail with a clear error. The influencer bundle does not use this file.

Where the marketing service is installed, create `~/.battuta/.env.marketer` from `marketing-service/.env.example` with mode 0600 (for example under `umask 077`). Set `GOOGLE_APPLICATION_CREDENTIALS` there to the absolute path of the Google Ads service-account key, and, for the sign-up totals, `BATTUTA_CLOUDFLARE_ACCOUNT_ID` and a read-only D1 token in `BATTUTA_CLOUDFLARE_D1_READ_TOKEN` (never the publishing token). `battuta-marketing` reads this file itself on each call, so every bot and drill gets the same settings; a variable already in the process environment wins, and a missing file is allowed for calls that need no login. The service refuses a file readable by its group or others, naming the path and never a value, so set its mode to 0600. Keep these values out of `.env.prod`. The sign-up totals also need `battuta-project` and `battuta-artifact` on PATH; they come from the same release as `battuta-marketing`.

Load the file and check required keys and worker selections by name only; values
are never printed:

```bash
env_file="$HOME/.battuta/.env.prod"
test -f "$env_file"
set -a
source "$env_file"
set +a
required="SUPABASE_URL SUPABASE_SECRET_KEY"
if [[ "${deployment:?Choose main or influencer}" == main ]]; then
  required+=" COS_TELEGRAM_TOKEN TELEGRAM_ALLOWED_USER_ID LINEAR_API_TOKEN SPARK_LOCAL_TOKEN"
fi
for key in $required; do
  [[ -n "${!key:-}" ]] || { printf 'STOP: %s is not set in %s\n' "$key" "$env_file" >&2; exit 1; }
done
if [[ -n "${LINEAR_API_TOKEN:-}" ]]; then
  battuta-project --help >/dev/null
fi
workers="$(compgen -v | sed -nE 's/^BATTUTA_WORKER_([1-9][0-9]*)_TYPE$/worker-\1/p' | sort -V | xargs)"
printf 'Selected workers: %s\n' "${workers:-none}"
battuta-bot-setup configure-release --root "$install_path" --env-file "$env_file" \
  --deployment "$deployment"
if [[ "$deployment" == influencer ]]; then
  for worker in $workers; do
    test -f "$HOME/.battuta/pi-bots/$worker/.pi/settings.json"
    test -f "$HOME/.battuta/pi-bots/$worker/.pi/mcp.json"
    test -f "$HOME/.battuta/pi-bots/$worker/.pi/harness-mcp.json"
  done
fi
```

Expected: the selected workers match the owner's intent, and configuration creates
separate flat private bot homes and role-appropriate generated files for the
chosen bundle only.

Setup does not copy or rewrite private model/authentication files or start bots.
CoS alone receives Telegram configuration. Repeating configuration preserves
existing private files.

Existing installations keep their `.pi/web-search.json` files on repeated
configuration. To apply the Battuta-owned web fetch settings, review the dry run
first, then apply it. The command changes only those keys and keeps every other
setting; restarting a running bot needs owner approval:

```bash
battuta-bot-setup update-web-config --root "$install_path" --env-file "$env_file"
battuta-bot-setup update-web-config --root "$install_path" --env-file "$env_file" --apply
```

Before activation, the owner must prepare provider authentication and each bot's
private model catalog using the model-proxy entry in the setup index. For main,
CoS, Manager and selected workers all use DirectSDK.
The influencer bundle needs only its worker provider. Use provider-only
preparation sessions, never a second process beside an active bot, and exit
without sending a message. Authentication/catalog preparation is not an
automated setup check; configuration alone does not establish readiness.

Complete any selected optional Google/Luma owner authorization through the setup
index. Luma's all-server connectivity check belongs after approved local-service
activation, not before those services exist.

## 5. Provision application services

In the same trusted private shell (from the download directory holding
`herald-drills.zip`), load the same environment used by services.
For the main bundle provision memory, Studio models, artifacts, and Herald; the influencer bundle
uses none of them. Before `battuta-artifact setup`, the env file must contain both
`BATTUTA_PRIVATE_ARTIFACT_BASE_URL` and `BATTUTA_PUBLIC_ARTIFACT_BASE_URL` (`https://<domain>`);
setup stops before any schema change otherwise. Existing installs must first rename `BATTUTA_ARTIFACT_BASE_URL` to `BATTUTA_PRIVATE_ARTIFACT_BASE_URL` in the env file; the old name is no longer read. Public artifacts now require a subdomain; republish any public artifact that has none with `--subdomain` before its next public sync:

```bash
env_file="$HOME/.battuta/.env.prod"
test -f "$env_file"
set -a
source "$env_file"
set +a
if [[ "${deployment:?Choose main or influencer}" == main ]]; then
  battuta-memory model install
  battuta-memory model verify --json
  battuta-memory doctor --json
  battuta-packaging install-studio-models
  battuta-packaging verify-studio-models
  node --version
  pnpm --version
  battuta-artifact setup
  battuta-herald sync-drill --zip herald-drills.zip --preserve-existing
  battuta-herald reconcile-system-jobs
fi
```

These provision the selected memory model/data, artifact schema, and (main only) Studio models and Herald built-in drills/system jobs without starting bots. Herald drill directories that already exist on the host are preserved, not overwritten, by the `--preserve-existing` flag.
If verification reports a mismatch, stop and report it; do not repair installed
data as a setup check. Studio setup details: [studio setup](docs/studio-service-setup.md).
Every command must succeed. Optional offline model input and detailed native
prerequisites belong to the component guides below. Do not invoke a model provider,
authenticate Pi, or message bots as a setup check.

## 6. Install services; activation is separate

```bash
env_file="$HOME/.battuta/.env.prod"
test -f "$env_file"
battuta-packaging install-services --root "$install_path" \
  --env-file "$env_file" --node "$node" \
  --deployment "${deployment:?Choose main or influencer}"
```

The main bundle writes CoS, Manager, LiteLLM, memory, artifact, studio, document, location, herald, NotebookLM, Colab machine tools
(`battuta-colab.service`), Caravan (`battuta-caravan.service`), and `battuta-worker@.service` definitions. The influencer bundle writes only the
`battuta-worker@.service` definition. Confirm the printed activation
list matches the table above before proceeding.

For the main bundle, run the NotebookLM pre-start checks before activation. They fail if port
8999 is in use or the operator's login file does not pass; stop and report, do not repair:

```bash
battuta-packaging notebooklm-check
```

Setup of the login file and the post-activation health check are in
[NotebookLM setup](docs/notebooklm-setup.md).
Also run the LiteLLM pre-start checks in [LiteLLM setup](docs/litellm-setup.md); they fail if
the pinned tool is missing or port 8908 is in use. Stop and report; do not repair.
It prints the exact reload/activation commands for the configured count, but does
not execute them. Conflicting units, symlinks, and excess running workers stop setup.
`--replace` requires explicit approval and stopped affected services; review custom
unit edits and drop-ins rather than silently discarding them.
This release changes the CoS and worker units. On a host where the docker group applies, upgrading
needs `install-services --replace`; the new unit text takes effect only after `daemon-reload` and a
restart of those units.

**Only after owner approval**, execute the printed `daemon-reload` and
`enable --now` commands. Workers may immediately claim queued work. Verify each
named service with `systemctl --user status`; failures require sanitized reporting,
not model calls or automatic recovery. An administrator may enable lingering for
this user if operation after logout/at boot is required.

### Studio port cutover (operator steps; not executed by setup)

`battuta-studio.service` binds `127.0.0.1:8902`. If another process already
occupies port 8902, stop that process first, then start `battuta-studio.service`
following the stop/start and owner-confirmation procedure above. Then check:

```bash
battuta-packaging verify-studio-models
curl -fsS http://127.0.0.1:8902/health
```

Every command must succeed. `/health` must report `"ready":true`; its `image`
field is `configured` only when `LITELLM_MASTER_KEY` is set. Models are installed under
`~/.battuta/studio-service/models/`. Existing assets in a previous installation
are left intact but are not automatically reused; allow time and disk space to
download the models once for the new location.

`battuta-bot-setup configure-release` updates setup-owned MCP entries in existing
private `.pi/mcp.json` files, preserves unrelated entries, and removes the retired
`speech` entry. Do not delete or replace the whole private file. Only CoS's Pi
session gets `studio` (`http://127.0.0.1:8902/mcp`). Eligible coder, researcher,
and ML delegated harnesses get Studio through their separate
`.pi/harness-mcp.json`. Manager, worker Pi sessions, and the influencer worker
get no Studio tools.

For rollback, follow the owner-approved stop/start procedure above and use the
matching prior release and its configuration. Do not assume a disabled legacy
entry or remove private state. Installed models and generated images under
`~/.battuta/studio-service/` remain untouched.

## Logs and explicitly requested Pi UI

Logs do not interrupt a worker or open its interactive UI. For a specifically
requested worker, for example worker-2:

```sh
journalctl --user -u battuta-worker@2.service -f
```

Opening the Pi UI requires **foreground maintenance and an explicitly named bot**.
Ask which bot if unspecified. Confirm a worker is idle or obtain approval to
interrupt it; stopping a process does not release its assignment claim.

Example `open-bot-ui.sh` below takes the named bot and installation as arguments.
It stops that service and opens **one bot in one tmux pane**. It never starts a
second process for the same bot, enables pane respawn, or restarts the service:

```bash
#!/usr/bin/env bash
set -euo pipefail
bot="${1:?Specify cos-bot, manager-bot, or worker-N for foreground maintenance}"
install_path="${2:?Specify the absolute installation path}"
case "$bot" in
  cos-bot) unit=battuta-cos.service ;;
  manager-bot) unit=battuta-manager.service ;;
  *)
    [[ "$bot" =~ ^worker-[1-9][0-9]*$ ]] || exit 1
    unit="battuta-worker@${bot#worker-}.service"
    ;;
esac
node="$(uv run --no-project --python 3.12 python -c 'import json,sys; print(json.load(open(sys.argv[1]))["node"])' "$install_path/bots/runtime.json")"
systemctl --user stop "$unit"
test "$(systemctl --user show "$unit" --property=ActiveState --value)" = inactive
tmux new-session -s "battuta-maint-$bot" -n "$bot" -- \
  battuta-packaging run-bot --root "$install_path" --bot "$bot" \
  --env-file "$HOME/.battuta/.env.prod" --node "$node" --mode foreground-maintenance
```

The launcher checks service state and holds the instance lock. A duplicate or
occupied session fails; do not bypass it. Foreground workers can claim real work.
**Detaching tmux leaves Pi running**: it is not permission to restart the service.

After the human exits Pi and verifies the maintenance pane/process has ended,
return the **same selected instance** to service in a separate action, for example:

```sh
systemctl --user start battuta-worker@2.service
```

Stop/launch/exit failures require an owner decision; no automatic restart or repair.

## Upgrading Spark hosts (FIS-264)

Hosts already running Spark must do both steps before restarting CoS. Without
them the fixes do not take effect, and CoS will not start.

1. Add `SPARK_LOCAL_TOKEN` to the private environment file if it is missing. Use
   a shared secret such as `openssl rand -hex 32`, and keep the file private
   (`chmod 600`). Both CoS and the Herald Spark drills read it.
2. Replace both Spark drill folders, `spark-triage` and `spark-explore`, under the
   Herald drills directory with the new versions. Updating only the code does not
   change the drills that Herald already has.

After the upgrade, a failed Spark drill run alerts CoS, at most once per six
hours for each job and error.

## Shared gateways

Shared gateway Workers are separate Cloudflare Workers that apps reach
through service bindings: `gdrive-gateway`, and the `auth-gateway` and
`auth-callback` pair for public app sign-in. Deploy each one with the manual
**Deploy Cloudflare Worker** workflow, described in
[Cloudflare Worker release](docs/cloudflare-workers-release.md), before publishing any app that binds it.
Each gateway's owner prerequisites and acceptance checks are in its own guide;
this runbook does not repeat them.

## Human acceptance

The human owns provider login/model selection and an authorized worker assignment
reaching Manager. For the main bundle, acceptance also includes a Telegram reply
from CoS. Use each bot's exact private agent
directory and the maintenance procedure; never copy another bot's authentication.
Service status proves startup only. Report setup as awaiting human acceptance until
the owner confirms it.

## Extension and skill setup index

| Component                                                              | Setup                                                                           |
| ---------------------------------------------------------------------- | ------------------------------------------------------------------------------- |
| Pi, Telegram, agent mail, project-spec, usage report, assignment watch | Compiled bundle plus install-runtime; remote Supabase is provisioned separately |
| Shared memory and nightly CoS dream                                    | [Memory setup](docs/memory-service-setup.md)                                    |
| Shared studio MCP (speech and images)                                  | [Studio setup](docs/studio-service-setup.md)                                    |
| Document parsing MCP (main only)                                       | [Document service setup](docs/doc-service-setup.md)                             |
| Location MCP and map exports (main only)                               | [Location service setup](docs/location-service-setup.md)                        |
| NotebookLM MCP for CoS and researcher harness (main only)              | [NotebookLM setup](docs/notebooklm-setup.md)                                    |
| LiteLLM model proxy for Studio images and Herald drills (main only)    | [LiteLLM setup](docs/litellm-setup.md)                                          |
| Colab machine tools for CoS and ML worker runs (main only)             | [Colab machine tools setup](docs/colab-service-setup.md)                        |
| Artifact service and CLI                                               | [Artifact setup](docs/artifact-service-setup.md)                                |
| Shared Cloudflare gateways (Google Drive, auth)                        | [Cloudflare Worker release](docs/cloudflare-workers-release.md)                 |
| Google sign-in for public apps (auth gateway)                          | [Auth gateway](docs/auth-gateway.md)                                            |
| Project-management CLI                                                 | Installed with the Python wheels above                                          |
| Assignment MCP                                                         | [Assignment setup](docs/assignments-setup.md)                                   |
| Assignment remote files                                                | [Remote files setup](docs/assignment-remote-files-setup.md)                     |
| Workers and numbered instances                                         | [Worker setup](docs/workers-setup.md)                                           |
| Delegated harnesses (Claude Code and Antigravity)                      | [Harness setup](docs/harness-setup.md)                                          |
| Pi model proxy (Claude DirectSDK)                                      | [Model proxy setup](docs/model-proxy-setup.md)                                  |
| CoS and worker browsers                                                | [Browser setup](docs/browser-setup.md)                                          |
| Google CLI                                                             | [Google setup](docs/gogcli-setup.md)                                            |
| Luma                                                                   | [Luma setup](docs/luma-setup.md)                                                |
| Herald scheduler and drills (main only)                                | [Herald service](docs/herald-service.md)                                        |
| Spark proactive assistant for CoS (main only)                          | [Spark setup](docs/spark.md)                                                    |
| Obsidian project notes (main only)                                     | `OBSIDIAN_FOLDER` in [private configuration](#4-create-private-configuration)   |
| Per-role skills                                                        | [Skill management](docs/skill-management.md)                                    |
| Source extensions/contributor tools                                    | [Pi extensions](docs/pi-extensions.md), [OpenCode](docs/opencode.md)            |
