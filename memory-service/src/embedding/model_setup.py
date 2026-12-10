"""Provision the pinned Qwen3 embedding and reranking files, never at server startup."""
from dataclasses import dataclass
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

MODEL = "qwen3-embedding-0.6b-int8"
REPOSITORY = "onnx-community/Qwen3-Embedding-0.6B-ONNX"
REVISION = "c25a394dd583836952667c12f008335071b3f43d"
FILES = {
    "onnx/model_int8.onnx": "6d0ea863f78b4a84afa3c7fcba1ec341572b5e28121aef77b7092b1dfdf679c7",
    "tokenizer.json": "def76fb086971c7867b829c23a26261e38d9d74e02139253b38aeb9df8b4b50a",
}
MAX_FILE = 700 * 1024 * 1024

RERANKER_MODEL = "qwen3-reranker-0.6b-int8"
RERANKER_REPOSITORY = "onnx-community/Qwen3-Reranker-0.6B-ONNX"
RERANKER_REVISION = "9995c50e2310679108a55f5ccd16ba8be9f17c20"
RERANKER_FILES = {
    "onnx/model_quantized.onnx": "c9428382bb48bb31e01a6034647c86d6270761781735cafbf6d5cb4a396d0450",
    "tokenizer.json": "aeb13307a71acd8fe81861d94ad54ab689df773318809eed3cbe794b4492dae4",
}
RERANKER_MAX_FILE = 1400 * 1024 * 1024


@dataclass(frozen=True)
class Spec:
    model: str
    repository: str
    revision: str
    files: dict
    max_file: int
    label: str


def embedder_spec() -> Spec:
    # Read at call time so tests can patch the module-level pins.
    return Spec(MODEL, REPOSITORY, REVISION, FILES, MAX_FILE, "embedding model")


def reranker_spec() -> Spec:
    return Spec(RERANKER_MODEL, RERANKER_REPOSITORY, RERANKER_REVISION, RERANKER_FILES, RERANKER_MAX_FILE, "reranking model")


def model_folder(home: Path, model: str = MODEL) -> Path:
    return home / ".cache/battuta/models" / model


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_model(home: Path, spec: Spec | None = None) -> dict:
    spec = spec or embedder_spec()
    folder = model_folder(home, spec.model)
    try:
        if folder.is_symlink():
            raise ValueError("Symlink model path")
        manifest = json.loads((folder / "battuta-manifest.json").read_text())
        if manifest.get("model") != spec.model or manifest.get("revision") != spec.revision or manifest.get("files") != spec.files:
            raise ValueError("Wrong model identity")
        for name, digest in spec.files.items():
            path = folder / name
            if path.is_symlink() or sha256(path) != digest:
                raise ValueError("Checksum mismatch")
        return manifest
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Verified {spec.label} unavailable; run battuta-memory model install") from error


def download(spec: Spec, name: str, destination: Path) -> None:
    url = f"https://huggingface.co/{spec.repository}/resolve/{spec.revision}/{name}"
    with urllib.request.urlopen(url, timeout=60) as response, destination.open("xb") as output:
        count = 0
        while chunk := response.read(1024 * 1024):
            count += len(chunk)
            if count > spec.max_file:
                raise RuntimeError("Model file exceeds download size limit")
            output.write(chunk)


def install_model(home: Path, source_dir: Path | None = None, spec: Spec | None = None) -> dict:
    spec = spec or embedder_spec()
    folder = model_folder(home, spec.model)
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.parent.is_symlink():
        raise RuntimeError("Unsafe symlink model cache")
    with (folder.parent / ".install.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if folder.exists():
            try:
                return verify_model(home, spec)
            except RuntimeError as error:
                raise RuntimeError("Unverified existing model cache; move it aside explicitly before model install") from error
        required = 2 * spec.max_file
        if shutil.disk_usage(folder.parent).free < required:
            raise RuntimeError(f"Insufficient disk space for model provisioning ({required / 1024**3:.1f} GiB required)")
        with tempfile.TemporaryDirectory(prefix=".battuta-model-", dir=folder.parent) as temp:
            staging = Path(temp) / spec.model
            for name, digest in spec.files.items():
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if source_dir is None:
                    download(spec, name, target)
                else:
                    shutil.copyfile(source_dir / name, target)
                if target.stat().st_size > spec.max_file or sha256(target) != digest:
                    raise RuntimeError(f"Model file checksum/size mismatch: {name}")
            manifest = {"model": spec.model, "repository": spec.repository, "revision": spec.revision, "files": spec.files}
            (staging / "battuta-manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
            os.rename(staging, folder)
        return verify_model(home, spec)
