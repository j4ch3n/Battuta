"""Long-lived CPU speech engines."""

import logging
import queue
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import sherpa_onnx

from .audio import decode_audio, encode_audio
from .normalize import Normalizer, load_lexicon

SAMPLE_RATE = 16000
RECOGNIZERS = 5
CHUNK_SECONDS = 30
CHUNK_STEP_SECONDS = 25
KOKORO = "kokoro-multi-lang-v1_0"
# Speaker ids from the model's speaker_names metadata, in order.
SPEAKERS = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova",
    "af_river", "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam",
    "am_michael", "am_onyx", "am_puck", "am_santa", "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
    "bm_daniel", "bm_fable", "bm_george", "bm_lewis", "ef_dora", "em_alex", "ff_siwis", "hf_alpha",
    "hf_beta", "hm_omega", "hm_psi", "if_sara", "im_nicola", "jf_alpha", "jf_gongitsune",
    "jf_nezumi", "jf_tebukuro", "jm_kumo", "pf_dora", "pm_alex", "pm_santa", "zf_xiaobei",
    "zf_xiaoni", "zf_xiaoxiao", "zf_xiaoyi", "zm_yunjian", "zm_yunxi", "zm_yunxia", "zm_yunyang",
    "em_santa",
)
DEFAULT_SPEAKER = "zf_xiaobei"

logger = logging.getLogger(__name__)


def chunk_bounds(length: int) -> list[tuple[int, int]]:
    size = CHUNK_SECONDS * SAMPLE_RATE
    step = CHUNK_STEP_SECONDS * SAMPLE_RATE
    last = max(length - size, 0)
    return [(start, min(start + size, length)) for start in [*range(0, last, step), last]]


def resolve_speaker(value: str | None) -> int:
    """Map a speaker name or id (0-53) to a Kokoro sid; unknown values fall back to the default."""
    value = (value or "").strip()
    if not value:
        return SPEAKERS.index(DEFAULT_SPEAKER)
    if value in SPEAKERS:
        return SPEAKERS.index(value)
    if value.isascii() and value.isdigit() and int(value) < len(SPEAKERS):
        return int(value)
    logger.warning("Unknown BATTUTA_SPEECH_TTS_SPEAKER %r; using default speaker %s", value, DEFAULT_SPEAKER)
    return SPEAKERS.index(DEFAULT_SPEAKER)


def tts_config(tts: Path):
    model = sherpa_onnx.OfflineTtsKokoroModelConfig(
        model=str(tts / "model.onnx"), voices=str(tts / "voices.bin"), tokens=str(tts / "tokens.txt"),
        lexicon=f"{tts / 'lexicon-us-en.txt'},{tts / 'lexicon-zh.txt'}",
    )
    return sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(kokoro=model, num_threads=2, provider="cpu"),
        rule_fsts=",".join(str(tts / name) for name in ("phone-zh.fst", "date-zh.fst", "number-zh.fst")),
    )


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
        config = tts_config(root / KOKORO)
        if not config.validate():
            raise ValueError("Kokoro TTS model configuration is invalid")
        self.tts = sherpa_onnx.OfflineTts(config)
        self.speaker = resolve_speaker(speaker)
        self.normalizer = Normalizer(load_lexicon(root / KOKORO / "lexicon-us-en.txt"))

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
        result = self.tts.generate(self.normalizer.normalize(text), sid=self.speaker, speed=1.0)
        if not len(result.samples):
            raise RuntimeError("Speech generation failed")
        return encode_audio(np.asarray(result.samples, dtype="<f4").tobytes(), result.sample_rate)
