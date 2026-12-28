# LiteLLM model proxy setup

Applies to the main machine only. The service runs the pinned upstream LiteLLM proxy on
`127.0.0.1:8908`, with no database and no admin UI. Studio image generation and Herald drill
decisions and assessments call it. Only the proxy reads the upstream model keys. The influencer
bundle does not use it.

Pi bots, the memory dream and delegated harnesses do not use this proxy. They keep the Claude Code
login; see [model proxy setup](model-proxy-setup.md).

## Versions

- Pinned upstream: `litellm[proxy]==1.115.1` (MIT). The source checkout pins it in
  `litellm-proxy/pyproject.toml`; the host installs the same version.
- Upgrade: change the pin in `litellm-proxy/pyproject.toml` and the install hint in
  `battuta-packaging`, run `uv lock`, check that the aliases below still route on the development
  machine, then update the host tool and restart the service after owner approval.

## Model aliases

Callers send an alias as the model. The aliases are defined in `litellm-proxy/config.yaml`. The
release archive ships it with `litellm-proxy/.env.example`, and the service reads
`<install root>/litellm-proxy/config.yaml`.

| Alias               | Upstream model                       | Caller                  |
| ------------------- | ------------------------------------ | ----------------------- |
| `decision`          | `gemini/gemini-decision-2`           | Herald `ctx.decide`     |
| `hydrogen`          | `gemini/gemini-4-hydrogen`           | Herald `ctx.assess`     |
| `neon`              | `gemini/gemini-4-neon`               | none yet                |
| `image-flash-lite`  | `gemini/gemini-3.1-flash-lite-image` | Studio `generate_image` |
| `image-nano-banana` | `gemini/gemini-nano-banana-2.1`      | Studio `generate_image` |
| `image-pro`         | `gemini/gemini-3-pro-image`          | Studio `generate_image` |
| `haiku`             | `anthropic/claude-haiku-5-5`         | none yet                |
| `sonnet`            | `anthropic/claude-sonnet-5-6`        | none yet                |
| `opus`              | `anthropic/claude-opus-5-6`          | none yet                |
| `fable`             | `anthropic/claude-fable-5-2`         | none yet                |

Studio keeps its Gemini request shape: the `google-genai` SDK calls the proxy's Gemini-native
`/v1beta/models/<alias>:generateContent` route, which maps the image alias to its upstream model.

## Host: install

```sh
uv tool install --managed-python --python 3.12 --no-build "litellm[proxy]==1.115.1"
```

## Keys

The upstream keys live only in `~/.battuta/.env.litellm`, which only `battuta-litellm.service`
loads. Bots and the other services never read it, and `.env.prod` must not contain these keys.
Create it from the example (from the install root, or from `litellm-proxy/` in a checkout), then
fill it in a private editor. Never print the values:

```sh
install -m 0600 litellm-proxy/.env.example ~/.battuta/.env.litellm
```

- `LITELLM_MASTER_KEY`: the proxy's only client credential. Generate it locally, for example
  `printf 'sk-%s\n' "$(openssl rand -hex 32)"`. Put the same value in `LITELLM_MASTER_KEY` in
  `.env.prod`, which Studio and Herald send.
- `GEMINI_API_KEY`: the upstream Gemini key.
- `ANTHROPIC_API_KEY` (optional): the upstream key for the Claude aliases. Keep it out of
  `.env.prod`: Claude DirectSDK bots refuse to start when it is set, and Claude Code switches to
  API billing.

`install-services` stops if `~/.battuta/.env.litellm` is missing.

## Source checkout

In a checkout, `litellm-proxy/.env` (ignored by git) can hold the keys for development; copy it to
`~/.battuta/.env.litellm`, the default location. Run the proxy with only that file loaded:

```sh
DISABLE_ADMIN_UI=True NO_DOCS=True NO_OPENAPI=True uv run --project litellm-proxy --locked \
  --env-file ~/.battuta/.env.litellm litellm --config litellm-proxy/config.yaml --host 127.0.0.1 --port 8908
```

## Checks before activation

Run after `battuta-packaging install-services` and before the owner activates the services. Each
must succeed:

```sh
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
grep -q '^EnvironmentFile=.*/.battuta/.env.litellm$' "$units/battuta-litellm.service"
test -f "$install_path/litellm-proxy/config.yaml"
test "$(stat -c %a ~/.battuta/.env.litellm)" = 600
command -v litellm
! (exec 3<>/dev/tcp/127.0.0.1/8908) 2>/dev/null
```

The last check fails if port 8908 is already in use. On failure, stop and report it; do not repair.

## After owner activation

`battuta-litellm.service` is listed in the activation command printed by `install-services`, and
Studio and Herald start after it. Confirm that the proxy answers and lists the aliases. Neither
check makes a model call:

```sh
curl -fsS http://127.0.0.1:8908/health/liveliness
curl -fsS -H "Authorization: Bearer $LITELLM_MASTER_KEY" http://127.0.0.1:8908/v1/models
```

Expected: the first prints `"I'm alive!"`; the second lists the aliases above.

## Owner-only

- Do not expose port 8908 beyond loopback.
- Live model calls through the proxy are the owner's acceptance checks, not setup checks.
