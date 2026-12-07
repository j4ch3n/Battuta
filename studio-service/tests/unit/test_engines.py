import queue
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from battuta_studio.speech import engines, phonemes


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


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, 2), ("", 2), ("  ", 2), ("bf_vale", 2), ("zf_001", 3), ("zm_100", 102), ("0", 0), ("47", 47), ("102", 102)],
    ids=["unset", "empty", "blank", "default-name", "chinese-name", "last-name", "first-id", "numeric-id", "last-id"],
)
def test_speaker_resolves_names_and_ids(value, expected, caplog):
    assert engines.resolve_speaker(value) == expected
    assert not caplog.records


@pytest.mark.parametrize("value", ["103", "-1", "nobody", "BF_VALE", "af_heart", "4.5", "²", "٣", "４５"])
def test_invalid_speaker_warns_and_uses_default(value, caplog):
    assert engines.resolve_speaker(value) == 2
    assert "BATTUTA_SPEECH_TTS_SPEAKER" in caplog.text and "bf_vale" in caplog.text


def test_speaker_table_matches_model_metadata():
    assert len(engines.SPEAKERS) == 103 and len(set(engines.SPEAKERS)) == 103
    assert engines.SPEAKERS[:4] == ("af_maple", "af_sol", "bf_vale", "zf_001") and engines.SPEAKERS[57:59] == ("zf_099", "zm_009")


ROWS = 8


class Session:
    """onnxruntime stand-in: each run returns one sample per input token, valued by the style it was given."""

    runs = []

    def __init__(self, path, options, providers):
        assert path.endswith("model.onnx") and providers == ["CPUExecutionProvider"]
        assert (options.intra_op_num_threads, options.inter_op_num_threads) == (2, 1)

    def get_modelmeta(self):
        return type("Meta", (), {"custom_metadata_map": {"sample_rate": "24000"}})()

    def run(self, outputs, inputs):
        self.runs.append(inputs)
        return [np.full(inputs["tokens"].shape[1], inputs["style"][0, 0], dtype=np.float32)]


class Normalizer:
    """wetext stand-in that returns the text unchanged."""

    def __init__(self, **config):
        assert config == {"lang": "auto", "operator": "tn"}

    def normalize(self, text):
        return text


@pytest.fixture
def engine(monkeypatch, tmp_path):
    Session.runs = []
    model = tmp_path / engines.KOKORO
    model.mkdir()
    (model / "tokens.txt").write_text("".join(f"{s} {i}\n" for i, s in enumerate(["ㄋ", "ㄧ", "2", "h", "ə", "k", ",", "."], 1)) + "  9\n", encoding="utf-8")
    (model / "lexicon-us-en.txt").write_text("hello h ə\n", encoding="utf-8")
    (model / "lexicon-zh.txt").write_text("你 ㄋ ㄧ 2\n", encoding="utf-8")
    # Style row r of speaker s is filled with s * 1000 + r so a run's output names the row it used.
    rows = np.arange(len(engines.SPEAKERS))[:, None, None] * 1000 + np.arange(ROWS)[None, :, None]
    np.broadcast_to(rows, (len(engines.SPEAKERS), ROWS, engines.STYLE_SIZE)).astype("<f4").tofile(model / "voices.bin")
    monkeypatch.setattr(engines, "RECOGNIZERS", 1)
    monkeypatch.setattr(engines.sherpa_onnx.OfflineRecognizer, "from_sense_voice", lambda **kwargs: object())
    monkeypatch.setattr(engines.ort, "InferenceSession", Session)
    monkeypatch.setattr(engines, "Guesser", lambda path: (lambda word: ["k"]))
    monkeypatch.setattr(engines, "Normalizer", Normalizer)
    monkeypatch.setattr(engines, "encode_audio", lambda pcm, rate: (np.frombuffer(pcm, "<f4"), rate))
    created = []

    def make(speaker=None):
        created.append(engines.SpeechEngine(tmp_path, speaker))
        return created[-1]

    yield make
    for item in created:
        item.chunks.shutdown()


def test_engine_synthesizes_with_resolved_speaker_style(engine):
    audio, rate = engine("zf_002").synthesize("你 hello")
    (inputs,) = Session.runs
    assert inputs["tokens"].tolist() == [[0, 1, 2, 3, 9, 4, 5, 0]] and inputs["speed"].tolist() == [1.0]
    assert rate == 24000 and audio.tolist() == [4 * 1000 + 6] * 8


def test_long_text_is_generated_in_chunks_and_joined(engine, monkeypatch):
    monkeypatch.setattr(phonemes, "MAX_TOKENS", 5)
    audio, _ = engine().synthesize("hello, hello, hello.")
    assert [run["tokens"].tolist() for run in Session.runs] == [[[0, 4, 5, 7, 0]], [[0, 4, 5, 7, 0]], [[0, 4, 5, 8, 0]]]
    assert audio.tolist() == [2 * 1000 + 3] * 15


def test_style_row_is_capped_at_the_last_voice_row(engine):
    audio, _ = engine().synthesize("hello " * 5)
    assert set(audio.tolist()) == {2 * 1000 + ROWS - 1}


def test_unspeakable_text_raises(engine):
    with pytest.raises(RuntimeError, match="Speech generation failed"):
        engine().synthesize("###")


def test_engine_normalizes_text_before_phonemizing(engine, monkeypatch):
    made = engine()
    seen = []
    monkeypatch.setattr(made.normalizer, "normalize", lambda text: f"normalised {text}")
    monkeypatch.setattr(made, "phonemizer", lambda text: seen.append(text) or [[1]])
    made.synthesize("$5")
    assert seen == ["normalised $5"]


def test_voices_file_that_does_not_fit_the_speakers_fails_at_start(engine, tmp_path):
    (tmp_path / engines.KOKORO / "voices.bin").write_bytes(b"\0" * 4 * 300)
    with pytest.raises(ValueError):
        engine()
