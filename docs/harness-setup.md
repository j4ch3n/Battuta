# Harness setup

Coder and researcher workers delegate work to headless Claude Code (`claude`)
and Antigravity (`agy`) through `pi-harness-delegate@0.9.0`.
Each run is a separate session on the worker host.

Harnesses execute delegated work; they do not select the worker's own Pi model.
See [model proxy setup](model-proxy-setup.md) for Pi providers and
[delegation](delegation.md) for execution behavior.

## Prerequisites

- `claude` on the worker's `PATH`, signed in by the host operator.
- `agy` on the worker's `PATH`, signed in with `agy acp --login`.
- Keep both credentials private and out of releases.

## Install

Run normal worker setup:

```sh
uv run --project scripts/bot_setup --locked battuta-bot-setup configure --root . --role worker
```

Setup installs the pinned package and creates missing mode templates under the
worker's private `.pi/delegate/templates/`. Existing templates are preserved.
To adopt a changed source template, move the private copy aside and rerun setup.

## Model table and effort

`config/assignment-lifecycle.yaml` defines:

- `delegate.models`: worker type and mode → `{ harness, model }`.
  Harness keys are `claude` and `agy`.
  Coder modes are `plan`, `implement`, and `review`; researcher modes are
  `plan`, `research`, and `review`.
- `delegate.effort`: assignment difficulty (`easy`, `medium`, `hard`,
  `hail_mary`) → reasoning effort (`low`, `medium`, `high`, `xhigh`).

The worker chooses the mode, scope, and objective. The extension resolves the
harness, model, and effort from synced settings. See
[assignment settings](assignments.md#lease-lifecycle) for the settings and sync flow.

## Harness skills

`[harness] skills` selects catalog skills independently of the bot's own skills.
Setup copies them into the harnesses' user skill directories:

- Claude Code: `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/`.
- Antigravity: `~/.gemini/antigravity-cli/skills/`.

These skills are available to delegated runs across the host. Existing files are
preserved; move a host copy aside and rerun setup to adopt source changes.
Research runs use the `research` template, which names the `research` skill.

## MCP servers

`[harness] mcp` selects servers for delegated runs. Coder and researcher workers
declare `battuta-doc` and `speech`; review runs use the same servers.

- **Claude Code:** setup registers servers in the user configuration with
  `claude mcp add-json`. Existing entries are preserved. The timeout is
  1020000 ms, above the document service's 15-minute blocking cap.
- **Antigravity:** setup writes the worker's `.pi/harness-mcp.json`.
  The proxy sends these servers on each ACP session, scoped to that worker's
  runs. It does not use Antigravity's global MCP configuration. ACP sessions
  have no per-server timeout setting.

The bot's own `[bot] mcp` declaration is separate. CoS, Manager, coder, and
researcher declare `battuta-doc` there, producing their own `.pi/mcp.json`.

## Installation checks

Run from the source root:

```sh
command -v claude && claude --version
command -v agy && agy --version
profile=bots/worker-coder   # or bots/worker-researcher
test -f "$profile/.pi/npm/node_modules/pi-harness-delegate/package.json"
grep -q '"extensions": \[\]' "$profile/.pi/settings.json"
templates="$HOME/.battuta/pi-bots/worker-1/.pi/delegate/templates"
test -f "$templates/plan.md" && test -f "$templates/review.md"
test -f "$templates/implement.md"   # researcher: research.md instead
test -s "$HOME/.battuta/pi-bots/worker-1/.pi/harness-mcp.json"
```

Use the configured worker number. For a researcher, also check its shared skill:

```sh
test -f "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/research/SKILL.md"
test -f "$HOME/.gemini/antigravity-cli/skills/research/SKILL.md"
```

For releases, check equivalent paths inside the installation and the compiled
launcher and proxies from the installation root:

```sh
test -f bots/worker-coder/.pi/extensions/assignment-worker/dist/claude-proxy.js
test -f bots/worker-coder/.pi/extensions/assignment-worker/dist/agy-proxy.js
test -f bots/worker-coder/.pi/extensions/assignment-worker/dist/harness-launcher.js
```

These checks make no model calls. If any check fails, stop before launching workers.
