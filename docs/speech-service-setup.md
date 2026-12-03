# Speech service installation

The speech MCP service runs locally for CoS and the delegated runs of researcher and coder workers on the main bundle (Oracle Linux ARM64). The influencer bundle does not include it.
Install the `battuta-speech` and `battuta-packaging` release wheels as described
in the release guide. Ask the administrator to provide FFmpeg with OGG/Opus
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
overwrite unknown or damaged data. An installation from an earlier release is
upgraded in place: the new models are downloaded and checked in a temporary
directory first, so a failed download leaves the old installation intact, then
copied in, and `manifest.json` is replaced last. Files from earlier releases,
such as the Pocket TTS folder `sherpa-onnx-pocket-tts-int8-2026-01-26/` and
`voice.wav`, are kept, not deleted. The upgrade does not check these leftover
files, so a missing or edited leftover does not block it; verification checks
only the files listed in the manifest. Runtime never downloads weights. The
directory is persistent and must not be removed when replacing a release.

`battuta-packaging install-services` writes the user unit without activating it.
Once approved, use `systemctl --user daemon-reload` and
`systemctl --user enable --now battuta-speech.service`. Check readiness with
`curl -fsS http://127.0.0.1:8902/health`. A successful response reports
`{"ready":true}`. Do not start bots or invoke models as a setup check.

See [speech operations](speech-service.md) for the tool and privacy contract.
