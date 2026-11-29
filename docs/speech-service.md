# Shared speech operations

One local server at `http://127.0.0.1:8902` serves CoS and Workers through MCP at
`/mcp`, and a plain REST route at `POST /tts` for text-to-OGG callers;
Manager's speech connection is disabled. `transcribe_audio` accepts a base64
audio file and returns a transcript. `synthesize_speech` accepts Chinese, English
or mixed text and returns base64 OGG/Opus audio. The tools do not send Telegram messages.
The service loads SenseVoice Small INT8 and Kokoro multi-lang v1.0 TTS once per
process. It
accepts at most 10 MB and 300 seconds of audio or 4,000 text characters.
Transcription splits audio into 30-second chunks that advance 25 seconds, so
neighbouring chunks overlap by 5 seconds. Each chunk carries its index. Chunks
wait in an in-memory queue and are decoded by five SenseVoice recognizers in
parallel; the transcripts are joined in index order with spaces and returned in
one response. Transcription requests are not capped. Synthesis runs one request
at a time, and excess requests fail. Two inference threads per recognizer are
provisional.

Speech inference stays local, but transcripts passed to cloud-backed agents may
leave the host. Audio conversion uses pipes, not persistent recordings. Access
to loopback and bot configuration is not a security boundary between processes
under the same OS user. Logs must not contain audio or transcriptions.

SenseVoice model licensing is described by [FunASR](https://github.com/modelscope/FunASR#license).
Kokoro multi-lang v1.0 is [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M)
in the sherpa-onnx export (`kokoro-multi-lang-v1_0`, archive about 350 MB). The
`LICENSE` file shipped in the archive is the Apache License, Version 2.0.
Review applicable model terms before use.

## Voice

Kokoro reads Chinese and English with its Chinese frontend and the US English
lexicon. `BATTUTA_SPEECH_TTS_SPEAKER` in the service environment selects one of
the model's 54 built-in speakers by name (for example `zf_xiaobei`) or by id
(0-53). Unset or empty uses the default, the Chinese female voice `zf_xiaobei`
(id 45). An unknown value logs a warning and uses the default; it never stops the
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
