"""Long-lived CPU speech engines."""

import logging
import queue
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime as ort
import sherpa_onnx
from wetext import Normalizer

from .audio import decode_audio, encode_audio
from .phonemes import Guesser, Phonemizer

SAMPLE_RATE = 16000
RECOGNIZERS = 5
CHUNK_SECONDS = 30
CHUNK_STEP_SECONDS = 25
KOKORO = "kokoro-multi-lang-v1_1"
G2P_WEIGHTS = "g2p_en-2.1.0/g2p_en/checkpoint20.npz"
STYLE_SIZE = 256
# Speaker ids from the model's speaker_names metadata, in order.
SPEAKERS = (
    "af_maple", "af_sol", "bf_vale", "zf_001", "zf_002", "zf_003", "zf_004", "zf_005", "zf_006",
    "zf_007", "zf_008", "zf_017", "zf_018", "zf_019", "zf_021", "zf_022", "zf_023", "zf_024", "zf_026",
    "zf_027", "zf_028", "zf_032", "zf_036", "zf_038", "zf_039", "zf_040", "zf_042", "zf_043", "zf_044",
    "zf_046", "zf_047", "zf_048", "zf_049", "zf_051", "zf_059", "zf_060", "zf_067", "zf_070", "zf_071",
    "zf_072", "zf_073", "zf_074", "zf_075", "zf_076", "zf_077", "zf_078", "zf_079", "zf_083", "zf_084",
    "zf_085", "zf_086", "zf_087", "zf_088", "zf_090", "zf_092", "zf_093", "zf_094", "zf_099", "zm_009",
    "zm_010", "zm_011", "zm_012", "zm_013", "zm_014", "zm_015", "zm_016", "zm_020", "zm_025", "zm_029",
    "zm_030", "zm_031", "zm_033", "zm_034", "zm_035", "zm_037", "zm_041", "zm_045", "zm_050", "zm_052",
    "zm_053", "zm_054", "zm_055", "zm_056", "zm_057", "zm_058", "zm_061", "zm_062", "zm_063", "zm_064",
    "zm_065", "zm_066", "zm_068", "zm_069", "zm_080", "zm_081", "zm_082", "zm_089", "zm_091", "zm_095",
    "zm_096", "zm_097", "zm_098", "zm_100",
)
DEFAULT_SPEAKER = "bf_vale"

logger = logging.getLogger(__name__)


def chunk_bounds(length: int) -> list[tuple[int, int]]:
    size = CHUNK_SECONDS * SAMPLE_RATE
    step = CHUNK_STEP_SECONDS * SAMPLE_RATE
    last = max(length - size, 0)
    return [(start, min(start + size, length)) for start in [*range(0, last, step), last]]


def resolve_speaker(value: str | None) -> int:
    """Map a speaker name or id (0-102) to a Kokoro sid; unknown values fall back to the default."""
    value = (value or "").strip()
    if not value:
        return SPEAKERS.index(DEFAULT_SPEAKER)
    if value in SPEAKERS:
        return SPEAKERS.index(value)
    if value.isascii() and value.isdigit() and int(value) < len(SPEAKERS):
        return int(value)
    logger.warning("Unknown BATTUTA_SPEECH_TTS_SPEAKER %r; using default speaker %s", value, DEFAULT_SPEAKER)
    return SPEAKERS.index(DEFAULT_SPEAKER)


class SpeechEngine:
    def __init__(self, root: Path, speaker: str | None = None):
        asr = root / "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
        self.recognizers = queue.Queue()
        for _ in range(RECOGNIZERS):
            self.recognizers.put(sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(asr / "model.int8.onnx"), tokens=str(asr / "tokens.txt"),
                num_threads=2, use_itn=True, debug=False,
            ))
        self.chunks = ThreadPoolExecutor(max_workers=RECOGNIZERS)
        tts = root / KOKORO
        self.phonemizer = Phonemizer(tts, Guesser(root / G2P_WEIGHTS))
        # wetext turns numbers, dates, times, money, units and symbols into words, in English or Chinese.
        self.normalizer = Normalizer(lang="auto", operator="tn")
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = 2, 1
        self.tts = ort.InferenceSession(str(tts / "model.onnx"), options, providers=["CPUExecutionProvider"])
        self.sample_rate = int(self.tts.get_modelmeta().custom_metadata_map["sample_rate"])
        # One style row per phoneme count for each speaker; a wrong voices.bin fails to reshape here.
        self.voices = np.fromfile(tts / "voices.bin", dtype="<f4").reshape(len(SPEAKERS), -1, STYLE_SIZE)
        self.speaker = resolve_speaker(speaker)

    def transcribe(self, data: bytes) -> str:
        samples = np.frombuffer(decode_audio(data), dtype="<i2").astype(np.float32) / 32768.0
        bounds = chunk_bounds(len(samples))
        futures = [self.chunks.submit(self._decode, index, samples[start:end]) for index, (start, end) in enumerate(bounds)]
        parts = [None] * len(futures)
        for future in futures:
            index, text = future.result()
            parts[index] = text
        return " ".join(part.strip() for part in parts if part.strip())

    def _decode(self, index: int, samples: np.ndarray) -> tuple[int, str]:
        recognizer = self.recognizers.get()
        try:
            stream = recognizer.create_stream()
            stream.accept_waveform(SAMPLE_RATE, samples)
            recognizer.decode_stream(stream)
            return index, stream.result.text
        finally:
            self.recognizers.put(recognizer)

    def synthesize(self, text: str) -> bytes:
        chunks = self.phonemizer(self.normalizer.normalize(text))
        if not chunks:
            raise RuntimeError("Speech generation failed")
        audio = np.concatenate([self._generate(ids) for ids in chunks])
        return encode_audio(audio.astype("<f4").tobytes(), self.sample_rate)

    def _generate(self, ids: list[int]) -> np.ndarray:
        style = self.voices[self.speaker, min(len(ids), self.voices.shape[1] - 1)][None, :]
        inputs = {"tokens": np.array([[0, *ids, 0]], dtype=np.int64), "style": style, "speed": np.array([1.0], dtype=np.float32)}
        return np.asarray(self.tts.run(None, inputs)[0], dtype=np.float32).reshape(-1)
