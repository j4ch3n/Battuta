# Model proxy setup

Pi bots use the `pi-claude-directsdk@1.0.2` model-provider plugin for `claude-directsdk`
models, by default for CoS, Manager and Workers, including Influencer.

Normal bot setup installs the plugins declared in `[packages] pi`. Each bot's
`[defaults] model` selects its own Pi model as `provider/model-id`; launchers pass
it with `--model` on every start.

These plugins provide model access, not [delegated execution](delegation.md).
Keep all login state private and out of releases.

## Claude DirectSDK proxy

`pi-claude-directsdk` uses the Claude Agent SDK and the host's Claude Code login,
not Pi's `anthropic` provider. Models use `claude-directsdk/<model-id>`.

### Prerequisites

- Node 20 or later and `claude` on the bot host's `PATH`.
- A Claude paid plan, signed in by the host operator with `claude auth login`.
- No `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or `ANTHROPIC_BASE_URL` in the
  bot's environment. The plugin refuses to start a session if any is present.

### Owner-performed catalog preparation

Before the first launch of a Claude-default bot, start Pi interactively with that
bot's agent directory. Open `/model`, wait for “Model catalogs refreshed”, and
confirm the manifest's model is listed. Exit without sending a message.
For this step, clear `PI_OFFLINE` and do not pass `--offline`.

The catalog snapshot is stored in the agent directory. Until it exists, launch
fails with `Model "claude-directsdk/<id>" not found`. A source worker launch checks
the snapshot first and stops with a catalog message naming this step when the
`claude-directsdk` list in `models-store.json` is empty or missing. A non-empty list
that lacks the manifest model is accepted, and Pi's own fallback applies.

`pi update --models` does not fill this provider: it loads no extension providers,
so it leaves the snapshot empty. Use the interactive step above.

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
