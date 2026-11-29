import queue
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from battuta_speech import engines


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, [(0, 0)]),
        (30, [(0, 30 * 16000)]),
        (55, [(0, 30 * 16000), (25 * 16000, 55 * 16000)]),
        (300, [(s * 16000, (s + 30) * 16000) for s in [*range(0, 270, 25), 270]]),
    ],
    ids=["empty", "single-chunk", "two-chunks", "many-chunks"],
)
def test_chunks_cover_audio_with_overlap(seconds, expected):
    assert engines.chunk_bounds(seconds * 16000) == expected


def test_transcription_joins_chunk_results_in_order(monkeypatch):
    class Stream:
        def __init__(self, samples):
            self.result = type("Result", (), {"text": f"{len(samples)}"})()

        def accept_waveform(self, rate, samples):
            assert rate == 16000
            self.samples = samples

    class Recognizer:
        def create_stream(self):
            return Stream([])

        def decode_stream(self, stream):
            stream.result.text = f" {len(stream.samples)} "

    engine = engines.SpeechEngine.__new__(engines.SpeechEngine)
    engine.recognizers = queue.Queue()
    engine.recognizers.put(Recognizer())
    engine.chunks = ThreadPoolExecutor(max_workers=1)
    monkeypatch.setattr(engines, "decode_audio", lambda data: np.zeros(55 * 16000, dtype="<i2").tobytes())
    assert engine.transcribe(b"audio") == f"{30 * 16000} {30 * 16000}"
    engine.chunks.shutdown()


def test_transcription_keeps_chunk_order_when_chunks_finish_out_of_order(monkeypatch):
    import time

    class Stream:
        result = type("Result", (), {"text": ""})()

        def accept_waveform(self, rate, samples):
            self.tag = round(float(samples[0]) * 32768)

    class Recognizer:
        def create_stream(self):
            return Stream()

        def decode_stream(self, stream):
            index = [0, 25, 50, 70].index(stream.tag)
            time.sleep((3 - index) * 0.02)
            stream.result = type("Result", (), {"text": f"chunk{index}"})()

    engine = engines.SpeechEngine.__new__(engines.SpeechEngine)
    engine.recognizers = queue.Queue()
    for _ in range(engines.RECOGNIZERS):
        engine.recognizers.put(Recognizer())
    engine.chunks = ThreadPoolExecutor(max_workers=engines.RECOGNIZERS)
    audio = np.repeat(np.arange(100), 16000).astype("<i2")
    monkeypatch.setattr(engines, "decode_audio", lambda data: audio.tobytes())
    assert engine.transcribe(b"audio") == "chunk0 chunk1 chunk2 chunk3"
    engine.chunks.shutdown()


def test_tts_config_builds_kokoro_on_cpu_with_zh_and_en_frontends(tmp_path):
    tts = tmp_path / engines.KOKORO
    config = engines.tts_config(tts)
    kokoro = config.model.kokoro
    assert (config.model.num_threads, config.model.provider) == (2, "cpu")
    assert (kokoro.model, kokoro.voices, kokoro.tokens) == (str(tts / "model.onnx"), str(tts / "voices.bin"), str(tts / "tokens.txt"))
    assert kokoro.lexicon == f"{tts / 'lexicon-us-en.txt'},{tts / 'lexicon-zh.txt'}"
    assert config.rule_fsts == ",".join(str(tts / name) for name in ("phone-zh.fst", "date-zh.fst", "number-zh.fst"))


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 45), ("", 45), ("  ", 45), ("zf_xiaobei", 45), ("af_heart", 3), ("em_santa", 53), ("0", 0), ("47", 47), ("53", 53)],
    ids=["unset", "empty", "blank", "default-name", "english-name", "last-name", "first-id", "numeric-id", "last-id"],
)
def test_speaker_resolves_names_and_ids(value, expected, caplog):
    assert engines.resolve_speaker(value) == expected
    assert not caplog.records


@pytest.mark.parametrize("value", ["54", "-1", "nobody", "ZF_XIAOBEI", "4.5", "²", "٣", "４５"])
def test_invalid_speaker_warns_and_uses_default(value, caplog):
    assert engines.resolve_speaker(value) == 45
    assert "BATTUTA_SPEECH_TTS_SPEAKER" in caplog.text and "zf_xiaobei" in caplog.text


def test_speaker_table_matches_model_metadata():
    assert len(engines.SPEAKERS) == 54 and len(set(engines.SPEAKERS)) == 54
    assert engines.SPEAKERS.index("zf_xiaobei") == 45 and engines.SPEAKERS[20] == "bf_alice"


def write_lexicon(root, *words):
    (root / engines.KOKORO).mkdir(parents=True, exist_ok=True)
    lines = [*words, *"abcdefghijklmnopqrstuvwxyz"]
    (root / engines.KOKORO / "lexicon-us-en.txt").write_text("".join(f"{word} x\n" for word in lines), encoding="utf-8")


def test_engine_synthesizes_with_resolved_speaker(monkeypatch, tmp_path):
    calls = {}

    class Tts:
        def __init__(self, config):
            calls["config"] = config

        def generate(self, text, sid=0, speed=1.0):
            calls["generate"] = (text, sid, speed)
            return type("Result", (), {"samples": [0.0, 0.5], "sample_rate": 24000})()

    monkeypatch.setattr(engines, "RECOGNIZERS", 1)
    monkeypatch.setattr(engines.sherpa_onnx.OfflineRecognizer, "from_sense_voice", lambda **kwargs: object())
    monkeypatch.setattr(engines.sherpa_onnx.OfflineTtsConfig, "validate", lambda self: True)
    monkeypatch.setattr(engines.sherpa_onnx, "OfflineTts", Tts)
    monkeypatch.setattr(engines, "encode_audio", lambda pcm, rate: (len(pcm), rate))
    write_lexicon(tmp_path, "你好", "hello")
    engine = engines.SpeechEngine(tmp_path, "zf_xiaoni")
    assert calls["config"].model.kokoro.model == str(tmp_path / engines.KOKORO / "model.onnx")
    assert engine.synthesize("你好 hello") == (8, 24000)
    assert calls["generate"] == ("你好 hello", 46, 1.0)
    assert not (tmp_path / "voice.wav").exists()
    engine.chunks.shutdown()


def test_engine_normalizes_text_before_generate(monkeypatch, tmp_path):
    texts = []

    class Tts:
        def __init__(self, config):
            pass

        def generate(self, text, sid=0, speed=1.0):
            texts.append(text)
            return type("Result", (), {"samples": [0.0], "sample_rate": 24000})()

    monkeypatch.setattr(engines, "RECOGNIZERS", 1)
    monkeypatch.setattr(engines.sherpa_onnx.OfflineRecognizer, "from_sense_voice", lambda **kwargs: object())
    monkeypatch.setattr(engines.sherpa_onnx.OfflineTtsConfig, "validate", lambda self: True)
    monkeypatch.setattr(engines.sherpa_onnx, "OfflineTts", Tts)
    monkeypatch.setattr(engines, "encode_audio", lambda pcm, rate: b"wav")
    write_lexicon(tmp_path, "hello", "dollars")
    engine = engines.SpeechEngine(tmp_path)
    engine.synthesize("你好 hello onnx $5")
    assert texts == ["你好 hello o n n x five dollars"]
    engine.chunks.shutdown()
