# Shared studio operations

One local server at `http://127.0.0.1:8902` serves CoS through MCP at `/mcp`, and the delegated
runs of coder, researcher and ML workers through their harness configuration
([harness MCP contract](delegation.md#harness-mcp-servers)). It offers speech (`transcribe_audio`,
`synthesize_speech`) and image generation (`generate_image`), and also serves a plain REST route at
`POST /tts` for text-to-OGG callers. Manager, the influencer worker and the worker bots' own Pi
sessions do not get it. `transcribe_audio` accepts a base64
audio file and returns a transcript. `synthesize_speech` accepts Chinese, English
or mixed text and returns base64 OGG/Opus audio. The tools do not send Telegram messages.
The service loads SenseVoice Small INT8 (through sherpa-onnx) and Kokoro
multi-lang v1.1 TTS (through onnxruntime) once per process. It
accepts at most 10 MB and 300 seconds of audio or 4,000 text characters.
Transcription splits audio into 30-second chunks that advance 25 seconds, so
neighbouring chunks overlap by 5 seconds. Each chunk carries its index. Chunks
wait in an in-memory queue and are decoded by five SenseVoice recognizers in
parallel; the transcripts are joined in index order with spaces and returned in
one response. Transcription requests are not capped. Synthesis runs one request
at a time, and excess requests fail. Two inference threads per recognizer are
provisional.

The distribution is `battuta-studio` and the unit is `battuta-studio.service`.
Models are provisioned with `battuta-packaging install-studio-models` under
`~/.battuta/studio-service/models/`; existing assets elsewhere are left intact
but not automatically reused.

Speech inference stays local, but transcripts passed to cloud-backed agents may
leave the host. Audio conversion uses pipes, not persistent recordings. Access
to loopback and bot configuration is not a security boundary between processes
under the same OS user. Logs must not contain audio or transcriptions.

SenseVoice model licensing is described by [FunASR](https://github.com/modelscope/FunASR#license).
Kokoro multi-lang v1.1 is [Kokoro-82M-v1.1-zh](https://huggingface.co/hexgrad/Kokoro-82M-v1.1-zh)
in the sherpa-onnx export (`kokoro-multi-lang-v1_1`, archive about 365 MB). The
`LICENSE` file shipped in the archive is the Apache License, Version 2.0.
English words missing from Kokoro's lexicon are guessed with the model weights
of [g2p_en](https://github.com/Kyubyong/g2p) 2.1.0 (Apache-2.0, recorded in its
`PKG-INFO`), taken from its PyPI source archive. Review applicable model terms
before use.

## Model installation contract

Packaging stages downloaded models in a temporary directory and checks SHA-256
before replacing installed files. It publishes `manifest.json` last. Unlisted
files are preserved and not checked; verification checks only manifest entries.
Unknown or damaged installations are refused rather than overwritten. Runtime
never downloads weights.

## Voice

Kokoro takes phonemes, which the service produces itself before each
synthesis. The text is first normalised by [wetext](https://github.com/pengzhendong/wetext)
(Apache-2.0): numbers, dates, clock times, money, units and symbols become words,
in English or Chinese depending on the text. Dates are read best in ISO form
(`2024-03-15`). An all-caps word of two to five letters is then spelled letter by
letter (`GPU`, and `GPUs` with a plural ending), except a few acronyms said as
words (NASA, SQL, REST, CRUD, JSON). Other English words are looked up in the US
English lexicon, then in -s/-es, -ed and -ing forms derived from their base words,
and otherwise guessed from the spelling by the g2p_en model. Chinese is matched
longest-word-first against the Chinese lexicon. Text longer than Kokoro's
510-phoneme window is generated in chunks, cut at the last punctuation mark that
fits, and joined. A character with no pronunciation is skipped with a warning.
wetext installs about 293 MB of rule files with the service, because its wheel
ships every language it supports.

`BATTUTA_SPEECH_TTS_SPEAKER` in the service environment selects one of
the model's 103 built-in speakers by name (for example `zf_001`) or by id
(0-102): three English voices (`af_maple`, `af_sol`, `bf_vale`) and 100 Chinese
voices. Unset or empty uses the default, the British English female voice
`bf_vale` (id 2). An unknown value logs a warning and uses the default; it never stops the
service. No reference voice file is used.

Actual ARM64 compatibility, concurrency, speech quality, and CPU/RAM usage must
be confirmed on the target host. Stop on incompatibility; do not fall back to a
hosted speech provider or silently substitute a model.

## REST text-to-OGG route

`POST /tts` takes a UTF-8 text body of at most 4,000 characters and returns raw
`audio/ogg` (OGG/Opus). It shares the synthesis code and single-request guard
used by `synthesize_speech`. Errors are plain text: `400` for empty, invalid, or
too-long text; `413` for oversized bodies; `503` when the service is busy or not
ready.

## Image generation

`generate_image` calls Google Gemini through the host LiteLLM proxy's Gemini
native route (`127.0.0.1:8908`) and saves each result as a local file, so it
needs the `LITELLM_MASTER_KEY` secret in the service environment. The proxy holds the
Gemini key; see [LiteLLM setup](litellm-setup.md). Without the key, speech works and
`generate_image` returns `not_configured`; `/health` stays 200. Image generation sends
the prompt to Google; the key and the raw request never appear in results or logs.
Studio reads no Google key names, such as `GEMINI_API_KEY` or `GOOGLE_API_KEY`.

Input (no other fields are accepted):

| Field          | Values                                    | Default                                                       |
| -------------- | ----------------------------------------- | ------------------------------------------------------------- |
| `prompt`       | text, 1 to 8,000 characters               | required                                                      |
| `aspect_ratio` | `1:1`, `3:4`, `4:3`, `9:16`, `16:9`       | `1:1`                                                         |
| `image_size`   | `1K`, `2K` (`1K` only for the lite model) | `1K`                                                          |
| `count`        | 1 or 2                                    | 1                                                             |
| `model`        | one of the service's allowed image models | `BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE` or the built-in default |

`BATTUTA_STUDIO_IMAGE_MODEL_OVERRIDE` is optional; without it the model is
`image-nano-banana`. The allowed models are the proxy aliases `image-nano-banana`,
`image-pro`, and `image-flash-lite`; see [LiteLLM setup](litellm-setup.md) for their upstream models. An unlisted setting
stops the service at startup with `invalid_config`; selecting `2K` with the
lite model is `invalid_request`.
Check the provider for model availability and price before relying on them.

Output is JSON: `images` (each with `path`, `mime_type`, `bytes`, `sha256`), `model`,
and an optional `text` caption. Files are written under
`~/.battuta/studio-service/images/YYYY-MM-DD/<uuid>.<ext>`; the extension follows
`mime_type` (`.png`, `.jpg` or `.webp`), which is the type Gemini returned and is
not converted. Any other type is a `safety_blocked` error and nothing is written.
Directories are mode 0700 and files 0600. No image data is returned, so callers on the same host attach the
file by path. After a successful write, Studio removes date-named image folders
older than 60 days; folders at the 60-day boundary, unrelated folders, and
symlinks are left alone. A cleanup failure is logged without failing the new image.

Tool errors have `isError` set and a JSON `{code, message}` body: `not_configured`,
`invalid_request`, `safety_blocked`, `permission_denied`,
`model_not_found`, `rate_limited`, `quota_exceeded`, `unavailable`,
`deadline_exceeded`, `storage_failed`. Messages never include the key or the
request. Speech tool errors keep their earlier plain-text form. One request makes
one provider call per image, in sequence, with no extra retry loop of its own.

`GET /health` returns `{"ready": bool, "speech": bool, "image": "configured" | "not_configured"}`.
It is 200 when speech is ready, and a missing key does not change that. It makes no
provider call.
