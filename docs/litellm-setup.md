# LiteLLM model proxy setup

Applies to the main machine only. The service runs the pinned upstream LiteLLM proxy on
`127.0.0.1:8908`, with no database and no admin UI. Studio image generation and Herald drill
decisions and assessments call it. Only the proxy reads the upstream model keys. The influencer
bundle does not use it.

Pi bots, the memory dream and delegated harnesses do not use this proxy. They keep the Claude Code
login; see [model proxy setup](model-proxy-setup.md).

## Versions

- Pinned upstream: `litellm[proxy]==1.115.1` (MIT). The source checkout pins it in
  `scripts/litellm/pyproject.toml`; the host installs the same version.
- Upgrade: change the pin in `scripts/litellm/pyproject.toml` and the install hint in
  `battuta-packaging`, run `uv lock`, check that the aliases below still route on the development
  machine, then update the host tool and restart the service after owner approval.

## Model aliases

Callers send an alias as the model. The proxy configuration ships in the `battuta-packaging`
wheel (`battuta_packaging/litellm.yaml`).

| Alias             | Upstream model                       | Caller                   |
| ----------------- | ------------------------------------ | ------------------------ |
| `decision`        | `gemini/gemini-decision-2`           | Herald `ctx.decide`      |
| `hydrogen`        | `gemini/gemini-4-hydrogen`           | Herald `ctx.assess`      |
| `neon`            | `gemini/gemini-4-neon`               | none yet                 |
| `image-cheap`     | `gemini/gemini-3.1-flash-lite-image` | `/v1/images/generations` |
| `image`           | `gemini/gemini-nano-banana-2.1`      | `/v1/images/generations` |
| `image-expensive` | `gemini/gemini-3-pro-image`          | `/v1/images/generations` |
| `haiku`           | `anthropic/claude-haiku-5-5`         | none yet                 |
| `sonnet`          | `anthropic/claude-sonnet-5-6`        | none yet                 |
| `opus`            | `anthropic/claude-opus-5-6`          | none yet                 |
| `fable`           | `anthropic/claude-fable-5-2`         | none yet                 |

Studio keeps its Gemini request shape: the `google-genai` SDK calls the proxy's Gemini
pass-through (`/gemini`) with the upstream image model names that Studio allows.

## Host: install

```sh
uv tool install --managed-python --python 3.12 --no-build "litellm[proxy]==1.115.1"
```

## Keys

Set these in the private environment file the services load (`.env.prod`); see `.env.example`.
Never print the values.

- `LITELLM_MASTER_KEY`: the proxy's only client credential, which Studio and Herald send. Generate
  it locally, for example `printf 'sk-%s\n' "$(openssl rand -hex 32)"`.
- `GEMINI_API_KEY`: the upstream Gemini key, read only by the proxy.
- `LITELLM_ANTHROPIC_API_KEY` (optional): the upstream key for the Claude aliases. Do not use the
  name `ANTHROPIC_API_KEY`. Claude DirectSDK bots refuse to start when it is set, and Claude Code
  switches to API billing.

## Checks before activation

Run after `battuta-packaging install-services` and before the owner activates the services. Each
must succeed:

```sh
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
grep -q 'run-component --component litellm' "$units/battuta-litellm.service"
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
