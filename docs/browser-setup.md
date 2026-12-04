# Browser setup and configuration

CoS and numbered workers use `npm:@amaster.ai/pi-browser-use@0.1.41` with the
host's Chromium. Manager has no browser package, skill, profile, or Chromium
requirement.

## Installation and ownership

Use the existing source configuration or release `install-runtime` and
`configure-release` flow. Pi owns declared-package installation; no additional
browser installer, MCP registration, or service is needed. Ask the administrator
to supply a missing OS browser; do not install OS packages during validation.

Installed CoS/worker `.pi/settings.json` files declare the package and shared
defaults: `sessionMode: "persistent"`, `headless: true`, and
`viewport: "1440x900"`. They contain no concrete instance profile or executable
path. Each deployed bot has its own private file under its agent directory:

```text
~/.battuta/pi-bots/<bot>/.pi/settings.json
```

The Manager role has no browser settings. Other selected roles get their own
private file. Setup preserves an existing private settings file; it need not
create one for a role without browser support.
Launchers set `PI_CODING_AGENT_DIR` to the selected bot's `.pi` directory while
keeping the installed role as cwd. All workers share installed code, not private
settings or browser data. Setup preserves unrelated private settings and rejects
conflicting browser values rather than overwriting them.

Each browser-enabled bot's private browser section selects its absolute
`~/.battuta/pi-bots/<bot>/.pi/browser-research` directory and
`executablePath: "${CHROME_PATH}"`. Alternative attached/isolated modes and live
sessions are disabled. At launch, Battuta discovers `chromium-browser` from the
actual launch PATH and exports its absolute path as `CHROME_PATH`. No executable
path is hard-coded or persisted. Missing Chromium stops Linux launch. macOS
source development can use standard Chrome discovery when that command is absent.

Existing checkout-local auth and sessions are left untouched, not automatically
moved; human authentication must use the selected private agent directory.
Never copy cookies,
authentication, or profiles between bots.
If a site needs login, the human owns authorized login for that bot; a headed
login is separate from normal headless operation and setup validation.

Do not create, edit, or delete `~/.pi/agent/settings.json` for Battuta. Global
values can still affect loading; stop and report conflicts or malformed JSON
rather than hiding them. See the [browser settings contract](bot-setup.md#browser-settings)
for precedence and interpolation.

## Minimal setup validation

Run as the bot user on the Linux host, with tracing disabled. Stop on any failure.
Set `bot` to each bot whose `bot.toml` enables the browser step, and repeat for every such bot:

```sh
set -eu
command -v chromium-browser >/dev/null
chromium-browser --version
bot="<instance name of a browser-enabled bot>"
private="$HOME/.battuta/pi-bots/$bot/.pi"
test -s "$private/settings.json"
test -d "$private/browser-research" && test -w "$private/browser-research"
test -d "$HOME/.battuta/browser-screenshot" && test -w "$HOME/.battuta/browser-screenshot"
```

The executable must be discoverable and report its version; private settings and
writable directories must exist. Do not dump settings/auth files, invoke Pi/models, browse accounts,
or message bots to validate setup. Browser use and CoS screenshot delivery remain
human acceptance, not an extension or Pi setup test suite.

Keep `~/.battuta/browser-screenshot/` writable. The owner manages temporary
files; do not delete them while an attachment may still be queued. Capture and
authorized delivery are owned by the `browser-evidence` skill; a queued
attachment is not proof of delivery.
