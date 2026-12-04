# Model proxy setup

Pi bots use two model-provider plugins:

| Plugin                      | Provider           | Default roles                 |
| --------------------------- | ------------------ | ----------------------------- |
| `pi-agy-acp@0.2.4`          | `antigravity-acp`  | CoS and Manager               |
| `pi-claude-directsdk@1.0.2` | `claude-directsdk` | Workers, including Influencer |

Normal bot setup installs the plugins declared in `[packages] pi`. Each bot's
`[defaults] model` selects its own Pi model as `provider/model-id`; launchers pass
it with `--model` on every start.

These plugins provide model access, not [delegated execution](delegation.md).
Keep all login state private and out of releases.

## Antigravity proxy

`pi-agy-acp` uses the official Antigravity CLI and a Google login, not a Gemini
API key. CoS and Manager default to `antigravity-acp/gemini-4-neon`.

### Prerequisites

- [Antigravity CLI](https://antigravity.google/docs/ide/extensions/acp/) 1.5.18
  or later on the bot host's `PATH`.
- A Google account with Neon access, signed in by the host operator.

### Owner-performed per-bot login

Concurrent bots need separate Antigravity homes. For each bot that installs
`pi-agy-acp`, setup and launch derive `PI_AGY_HOME` as
`<PI_CODING_AGENT_DIR>/antigravity-acp`, for example
`~/.battuta/pi-bots/cos-bot/.pi/antigravity-acp`.

The derived value overrides the env file and inherited environment; do not set
`PI_AGY_HOME` in persistent configuration. Bots without the plugin receive no `PI_AGY_HOME`.
Setup does not copy login state. Each derived home needs its own sign-in:

```sh
agy acp --gemini-dir <derived-home> --app-data-dir agy --login
```

These flags are listed by `agy acp --help`; the bridge uses the first two.
**Login with this flag combination has not been verified with a real account.**
A default interactive `agy` login alone does not establish that each derived
home is authenticated.

### Owner-performed catalog preparation

Before each bot's first launch, the owner starts Pi with only this extension
loaded, so normal bot extensions cannot start work. For source CoS, run:

```sh
PI_CODING_AGENT_DIR="$HOME/.battuta/pi-bots/cos-bot/.pi" \
PI_AGY_HOME="$HOME/.battuta/pi-bots/cos-bot/.pi/antigravity-acp" \
pnpm --dir bots/cos-bot exec pi --approve --no-extensions --no-session \
  -e ./.pi/npm/node_modules/pi-agy-acp/index.ts
```

Run `/agy-acp refresh`, confirm `/model` lists `antigravity-acp/gemini-4-neon`,
then exit without sending a message. Repeat for `bots/manager-bot`.
Use Manager's matching private directory and Antigravity home when repeating.
These provider-only commands bypass the launcher, so explicitly supply the same
derived home for this command only; do not change persistent configuration.
This is an owner
preparation session, not an automated check; never run it beside an active bot.
Refreshing the catalog does not call a model.

For a release, run from the installed role directory and replace `pnpm ... exec pi`
with `node node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js`,
retaining both private environment variables and the extension flags.

### Non-launch installation checks

```sh
command -v agy && agy --version
test -f bots/cos-bot/.pi/npm/node_modules/pi-agy-acp/package.json
test -f bots/manager-bot/.pi/npm/node_modules/pi-agy-acp/package.json
```

## Claude DirectSDK proxy

`pi-claude-directsdk` uses the Claude Agent SDK and the host's Claude Code login,
not Pi's `anthropic` provider. Models use `claude-directsdk/<model-id>`.

### Prerequisites

- Node 20 or later and `claude` on the bot host's `PATH`.
- A Claude paid plan, signed in by the host operator with `claude auth login`.
- No `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or `ANTHROPIC_BASE_URL` in the
  bot's environment. The plugin refuses to start a session if any is present.

### Owner-performed catalog preparation

Before the first launch of a Claude-default bot, the owner starts only its
provider extension, with that instance's private agent directory. For source
worker-1 using the coder profile:

```sh
PI_CODING_AGENT_DIR="$HOME/.battuta/pi-bots/worker-1/.pi" \
pnpm --dir bots/worker-coder exec pi --approve --no-extensions --no-session \
  -e ./.pi/npm/node_modules/pi-claude-directsdk/extensions/claude-directsdk/index.ts
```

Use the selected type/number; do not run beside an active instance. For a release,
use the installed role directory and bundled Node CLI as above. Open `/model`,
wait for “Model catalogs refreshed”, and
confirm the manifest's model is listed. Exit without sending a message.

The catalog snapshot is stored in the agent directory. Until it exists, launch
fails with `Model "claude-directsdk/<id>" not found`.

### Non-launch installation checks

```sh
command -v claude && claude --version
claude auth status
test -f bots/worker-coder/.pi/npm/node_modules/pi-claude-directsdk/package.json
```

Repeat the package check for every bot profile that installs the plugin.
For releases, use paths inside the installation. These checks make no model
calls. If a command fails or an expected file is missing, stop before launching.

Live bot/provider acceptance is separate from setup; see
[model acceptance](bot-setup.md#model-acceptance). Do not send a message to
validate installation.
