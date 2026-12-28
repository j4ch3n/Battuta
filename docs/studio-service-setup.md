# Studio service installation

The studio MCP service (speech and image generation) runs locally for CoS and the delegated runs of coder, researcher and ML workers on the main bundle (Oracle Linux ARM64). The influencer bundle does not include it.
The release runbook must already have installed `battuta-studio` and
`battuta-packaging`. Ask the administrator to provide FFmpeg with OGG/Opus
support before setup; do not modify system packages during setup.

```sh
command -v ffmpeg
ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libopus
battuta-packaging install-studio-models
battuta-packaging verify-studio-models
```

Every command must succeed. Packaging downloads pinned model archives (no
reference voice), validates SHA-256, and installs the required files under
`~/.battuta/studio-service/models/`. It reuses a verified installation at that
location and refuses to overwrite unknown or damaged data. Assets from an older
installation are left intact but are not automatically reused, so allow time
and disk space for one download. Stop and report any failure; do not delete
data or rerun provisioning as a repair check. Runtime
never downloads weights. The directory is persistent and must not be removed.

## Image generation key

Image generation is optional and runs through the host LiteLLM proxy; see
[LiteLLM setup](litellm-setup.md). Set `LITELLM_MASTER_KEY` in the private environment file
the services load (and optionally `BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE`); see `.env.example`
for the names. Never print the value. Without it, speech works and
`generate_image` reports `not_configured`. An invalid model override stops Studio
at startup. Generated images are written under
`~/.battuta/studio-service/images/YYYY-MM-DD/`. `battuta-studio.service` creates
`~/.battuta/studio-service` (mode 0700) before start via `ExecStartPre` and grants
`ReadWritePaths` for it; Studio creates the `images/` directories on first
generation. The file extension follows the returned `mime_type` (`.png`, `.jpg` or `.webp`).

## Activation

Release unit generation and approved activation belong to the release runbook,
which writes `battuta-studio.service` without activating it. If another process
already occupies port 8902, follow the release guide's port-conflict and
stop/start confirmation procedure before starting the unit.

## Validation

File and HTTP checks only; do not start bots or invoke models. Each must succeed:

```sh
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
test -f "$units/battuta-studio.service"
grep -q '^ReadWritePaths=' "$units/battuta-studio.service"
battuta-packaging verify-studio-models
curl -fsS http://127.0.0.1:8902/health
```

`/health` returns JSON with `"ready":true` and `"speech":true`. Its `"image"`
field reads `configured` when `LITELLM_MASTER_KEY` is set and `not_configured`
otherwise; `not_configured` is acceptable if image generation is not wanted. The
health check makes no call to the image provider.

See [studio operations](studio-service.md) for the tool and privacy contract.
