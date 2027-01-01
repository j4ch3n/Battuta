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

The catalog snapshot is stored in the agent directory. Until it exists, launch
fails with `Model "claude-directsdk/<id>" not found`.

To fill the model list, clear `PI_OFFLINE` in the environment, do not pass
`--offline`, open `/model`, and confirm the model named in the bot's manifest is
listed. The message “Model catalogs refreshed” alone is not proof that the model
is listed.

### Existing workers gaining the browser step

An existing worker whose type gains the browser step (for example, a marketer
worker that predates the browser step) runs this once, after the upgrade and
before starting the worker:

```sh
battuta-bot-setup configure-browser --profile <installed profile> --bot-dir <private bot directory> --bot worker-<N>
```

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
