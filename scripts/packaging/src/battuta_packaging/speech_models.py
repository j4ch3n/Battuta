"""Provision pinned speech assets during release setup."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tarfile
import tempfile
from urllib.request import urlopen


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    sha256: str
    files: tuple[str, ...]


ASSETS = [
    Asset(
        "sensevoice",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2",
        "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
        ("sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/model.int8.onnx", "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/tokens.txt"),
    ),
    Asset(
        "kokoro",
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_1.tar.bz2",
        "b78e1ac42b852e839cceaafbe88f66806bf5860992d1d7b9a3f2ad1198427aed",
        tuple(f"kokoro-multi-lang-v1_1/{name}" for name in (
            "model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt", "lexicon-zh.txt", "LICENSE",
        )),
    ),
    # g2p_en's model weights for guessing English words missing from the lexicon; PKG-INFO records its Apache-2.0 licence.
    Asset(
        "g2p_en",
        "https://files.pythonhosted.org/packages/5f/22/2c7acbe6164ed6cfd4301e9ad2dbde69c68d22268a0f9b5b0ee6052ed3ab/g2p_en-2.1.0.tar.gz",
        "32ecb119827a3b10ea8c1197276f4ea4f44070ae56cbbd01f0f261875f556a58",
        ("g2p_en-2.1.0/g2p_en/checkpoint20.npz", "g2p_en-2.1.0/PKG-INFO"),
    ),
]


def download(url: str, target: Path) -> None:
    with urlopen(url, timeout=60) as source, target.open("wb") as output:
        shutil.copyfileobj(source, output)


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def safe_path(root: Path, name: str) -> Path:
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise ValueError(f"Invalid speech asset: {name}")
    for parent in reversed(PurePosixPath(name).parents[:-1]):
        if (root / parent).is_symlink():
            raise ValueError("Speech directory must not use symlinks")
    return root / name


def check_files(root: Path, manifest: dict) -> None:
    for name, expected in manifest.items():
        path = safe_path(root, name)
        if path.is_symlink() or not path.is_file() or digest(path) != expected:
            raise ValueError(f"Invalid speech asset: {name}")


def read_manifest(root: Path) -> dict:
    metadata = json.loads((root / "manifest.json").read_text())
    if not isinstance(metadata["sources"], dict) or not isinstance(metadata["files"], dict):
        raise TypeError("Model manifest is invalid")
    return metadata


def verify_models(home: Path) -> None:
    root = home / ".battuta/studio-service/models"
    if root.parent.parent.is_symlink() or root.parent.is_symlink() or root.is_symlink():
        raise ValueError("Speech directory must not use symlinks")
    try:
        metadata = read_manifest(root)
        if metadata["sources"] != {asset.name: asset.sha256 for asset in ASSETS}:
            raise ValueError("Installed speech assets belong to a different release")
        manifest = metadata["files"]
        if set(manifest) != {name for asset in ASSETS for name in asset.files}:
            raise ValueError("Model manifest does not match configured assets")
        # Only the manifest's files are checked; files left by earlier releases are ignored, never removed.
        check_files(root, manifest)
    except (OSError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as error:
        raise ValueError("Speech assets missing or invalid; provision them first") from error


def stage_assets(temporary: Path, stage: Path, assets: list[Asset]) -> dict:
    manifest = {}
    for asset in assets:
        archive = temporary / asset.name
        download(asset.url, archive)
        if digest(archive) != asset.sha256:
            raise ValueError(f"Checksum mismatch: {asset.name}")
        found = {}
        with tarfile.open(archive, "r:*") as tar:
            for member in tar:
                path = PurePosixPath(member.name)
                if path.is_absolute() or ".." in path.parts or member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                    raise ValueError("Unsafe model archive")
                if member.name in asset.files:
                    if not member.isfile():
                        raise ValueError("Invalid model asset")
                    target = stage / member.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source = tar.extractfile(member)
                    if source is None:
                        raise ValueError("Invalid model asset")
                    with source, target.open("xb") as output:
                        shutil.copyfileobj(source, output)
                    found[member.name] = digest(target)
        if not set(asset.files).issubset(found):
            raise ValueError(f"Missing files in {asset.name}")
        manifest.update(found)
    return manifest


def write_manifest(directory: Path, files: dict) -> None:
    temporary = directory / ".manifest.json.tmp"
    temporary.write_text(json.dumps({"sources": {asset.name: asset.sha256 for asset in ASSETS}, "files": files}))
    temporary.replace(directory / "manifest.json")


def upgrade_models(root: Path) -> None:
    """Add this release's assets beside an earlier install; nothing is deleted.

    Only files of assets this release keeps are checked; leftovers are neither checked nor removed.
    """
    try:
        previous = read_manifest(root)
        kept = [asset for asset in ASSETS if previous["sources"].get(asset.name) == asset.sha256 and set(asset.files).issubset(previous["files"])]
        files = {name: value for name, value in previous["files"].items() if any(name in asset.files for asset in kept)}
        check_files(root, files)
    except (OSError, TypeError, KeyError, AttributeError, ValueError) as error:
        raise ValueError("Speech directory holds unknown or damaged data; refusing to overwrite it") from error
    with tempfile.TemporaryDirectory(prefix=".speech-", dir=root.parent) as temporary:
        stage = Path(temporary) / "assets"
        stage.mkdir(mode=0o700)
        staged = stage_assets(Path(temporary), stage, [asset for asset in ASSETS if asset not in kept])
        for name, value in staged.items():
            target = safe_path(root, name)
            if (target.exists() or target.is_symlink()) and not (target.is_file() and not target.is_symlink() and digest(target) == value):
                raise ValueError(f"Speech directory holds unknown data at {name}; refusing to overwrite it")
        for name in staged:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            (stage / name).replace(target)
        write_manifest(root, {**files, **staged})


def install_models(home: Path) -> None:
    root = home / ".battuta/studio-service/models"
    if root.parent.parent.is_symlink() or root.parent.is_symlink():
        raise ValueError("Speech directory must not use symlinks")
    if root.exists() or root.is_symlink():
        if root.is_symlink():
            raise ValueError("Speech directory must not be a symlink")
        try:
            verify_models(home)
        except ValueError:
            upgrade_models(root)
            verify_models(home)
        return
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".speech-", dir=root.parent) as temporary:
        stage = Path(temporary) / "assets"
        stage.mkdir(mode=0o700)
        write_manifest(stage, stage_assets(Path(temporary), stage, ASSETS))
        stage.rename(root)
