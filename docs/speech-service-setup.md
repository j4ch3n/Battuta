# Speech service installation

The speech MCP service runs locally for CoS and the delegated runs of researcher and coder workers on the main bundle (Oracle Linux ARM64). The influencer bundle does not include it.
The release runbook must already have installed `battuta-speech` and
`battuta-packaging`. Ask the administrator to provide FFmpeg with OGG/Opus
support before setup; do not modify system packages during setup.

```sh
command -v ffmpeg
ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libopus
battuta-packaging install-speech
battuta-packaging verify-speech
```

Every command must succeed. Packaging downloads pinned model archives (no
reference voice), validates SHA-256, and installs the required files under
`~/.battuta/speech-service/`. It reuses a verified installation and refuses to
overwrite unknown or damaged data. Stop and report any failure; do not delete
data or rerun provisioning as a repair check. Runtime
never downloads weights. The directory is persistent and must not be removed.

Release unit generation and approved activation belong to the release runbook.
After approved activation, check readiness with
`curl -fsS http://127.0.0.1:8902/health`. A successful response reports
`{"ready":true}`. Do not start bots or invoke models as a setup check.

See [speech operations](speech-service.md) for the tool and privacy contract.
