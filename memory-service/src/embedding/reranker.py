"""In-process Qwen3-Reranker: one yes/no judgement per query and document pair."""
import time
from pathlib import Path

import numpy as np

MAX_TOKENS = 8192
# Estimate for one pair before any has been timed; the running average replaces it after the first pair.
INITIAL_PAIR_SECONDS = 0.8
INSTRUCTION = "Given a question, retrieve passages that answer it"
SYSTEM = ('Judge whether the Document meets the requirements based on the Query and the Instruct provided. '
          'Note that the answer can only be "yes" or "no".')


class QwenReranker:
    def __init__(self, model_dir: Path, session=None, tokenizer=None):
        if session is None:
            import onnxruntime
            session = onnxruntime.InferenceSession(str(model_dir / "onnx/model_quantized.onnx"), providers=["CPUExecutionProvider"])
        if tokenizer is None:
            from tokenizers import Tokenizer
            tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self._session = session
        self._tokenizer = tokenizer
        self._inputs = {item.name for item in session.get_inputs()}
        self._cache = [(item.name, item.shape) for item in session.get_inputs() if item.name.startswith("past_key_values")]
        self._yes = tokenizer.token_to_id("yes")
        self._no = tokenizer.token_to_id("no")
        self._pair_seconds = INITIAL_PAIR_SECONDS

    def score(self, query: str, documents: list[str]) -> list[float]:
        """Probability that each document answers the query. One sequence per run: batching with padding skews results."""
        return [self._score(query, document) for document in documents]

    def score_within(self, query: str, documents: list[str], deadline: float, clock=time.monotonic) -> list[float | None]:
        """Score documents in order until the deadline. A pair starts only if its estimated duration fits before the deadline;
        documents not scored get None. Every document after the first skipped one is also None."""
        scores: list[float | None] = [None] * len(documents)
        for index, document in enumerate(documents):
            started = clock()
            if started + self._pair_seconds > deadline:
                break
            scores[index] = self._score(query, document)
            elapsed = clock() - started
            self._pair_seconds = (self._pair_seconds + elapsed) / 2
        return scores

    def _prompt(self, query: str, document: str) -> str:
        return (f"<|im_start|>system\n{SYSTEM}<|im_end|>\n"
                f"<|im_start|>user\n<Instruct>: {INSTRUCTION}\n\n<Query>: {query}\n\n<Document>: {document}<|im_end|>\n"
                "<|im_start|>assistant\n<think>\n\n</think>\n\n")

    def _score(self, query: str, document: str) -> float:
        ids = list(self._tokenizer.encode(self._prompt(query, document)).ids)[-MAX_TOKENS:]
        input_ids = np.array([ids], dtype=np.int64)
        feeds = {"input_ids": input_ids, "attention_mask": np.ones_like(input_ids)}
        if "position_ids" in self._inputs:
            feeds["position_ids"] = np.arange(len(ids), dtype=np.int64)[None, :]
        for name, shape in self._cache:
            feeds[name] = np.zeros((1, shape[1], 0, shape[3]), dtype=np.float32)
        logits = self._session.run(["logits"], feeds)[0][0, -1]
        # softmax over [yes, no], evaluated stably as a sigmoid of the difference.
        margin = float(logits[self._yes]) - float(logits[self._no])
        return 1.0 / (1.0 + float(np.exp(-margin)))


def load_reranker(home: Path) -> QwenReranker | None:
    """Verified local reranker, or None so recall falls back to retrieval similarity."""
    import logging
    from .model_setup import model_folder, reranker_spec, verify_model
    try:
        verify_model(home, reranker_spec())
        return QwenReranker(model_folder(home, reranker_spec().model))
    except Exception as error:  # the service keeps running without a reranker
        logging.getLogger(__name__).warning("Reranker unavailable: %s", error)
        return None
