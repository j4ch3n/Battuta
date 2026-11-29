import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from battuta_packaging import speech_models as models


def archive(name, content=b"weights", kind=tarfile.REGTYPE):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:bz2") as tar:
        entry = tarfile.TarInfo(name)
        entry.type = kind
        if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            entry.linkname = "../../outside"
        else:
            entry.size = len(content)
        tar.addfile(entry, io.BytesIO(content) if kind == tarfile.REGTYPE else None)
    return result.getvalue()


def test_install_reuses_verified_assets(tmp_path, monkeypatch):
    data = archive("model/model.onnx")
    assets = [models.Asset("model", "https://example.test/model", hashlib.sha256(data).hexdigest(), ("model/model.onnx",))]
    monkeypatch.setattr(models, "ASSETS", assets)
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(data))
    models.install_models(tmp_path)
    assert (tmp_path / ".battuta/speech-service/model/model.onnx").read_bytes() == b"weights"
    monkeypatch.setattr(models, "download", lambda *args: pytest.fail("downloaded twice"))
    models.install_models(tmp_path)


@pytest.mark.parametrize("name,kind", [("../escape", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE), ("model/../../escape", tarfile.REGTYPE), ("model/link", tarfile.SYMTYPE),
                                       ("model/espeak-ng-data/link", tarfile.SYMTYPE), ("model/espeak-ng-data/hard", tarfile.LNKTYPE), ("model/dict/../../escape", tarfile.REGTYPE)],
                         ids=["parent-traversal", "absolute-path", "nested-traversal", "symlink-member", "folder-symlink", "folder-hardlink", "folder-traversal"])
def test_rejects_unsafe_archives(tmp_path, monkeypatch, name, kind):
    data = archive(name, kind=kind)
    files = (name,) if "espeak" not in name and "dict" not in name else ("model/espeak-ng-data/", "model/dict/")
    monkeypatch.setattr(models, "ASSETS", [models.Asset("model", "https://example.test/model", hashlib.sha256(data).hexdigest(), files)])
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(data))
    with pytest.raises(ValueError, match="Unsafe model archive"):
        models.install_models(tmp_path)
    assert not (tmp_path / "escape").exists()


def bundle(entries):
    """entries: name -> bytes for files, None for directories."""
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:bz2") as tar:
        for name, content in entries.items():
            entry = tarfile.TarInfo(name)
            if content is None:
                entry.type = tarfile.DIRTYPE
                tar.addfile(entry)
            else:
                entry.size = len(content)
                tar.addfile(entry, io.BytesIO(content))
    return result.getvalue()


KOKORO = {"tts": None, "tts/model.onnx": b"model", "tts/espeak-ng-data": None, "tts/espeak-ng-data/voices/zh": b"zh",
          "tts/espeak-ng-data/phontab": b"phon", "tts/dict": None, "tts/dict/jieba.dict.utf8": b"jieba", "tts/README.md": b"skip"}
POCKET = {"pocket/encoder.onnx": b"pocket", "voice.wav": b"reference"}


def kokoro_asset(data):
    return models.Asset("kokoro", "https://example.test/kokoro", hashlib.sha256(data).hexdigest(), ("tts/model.onnx", "tts/espeak-ng-data/", "tts/dict/"))


def serve(monkeypatch, payloads):
    def download(url, target):
        target.write_bytes(payloads[url])
    monkeypatch.setattr(models, "download", download)


def snapshot(root):
    return {path: path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


def test_installs_folder_assets_and_records_every_file(tmp_path, monkeypatch):
    data = bundle(KOKORO)
    monkeypatch.setattr(models, "ASSETS", [kokoro_asset(data)])
    serve(monkeypatch, {"https://example.test/kokoro": data})
    models.install_models(tmp_path)
    root = tmp_path / ".battuta/speech-service"
    assert (root / "tts/espeak-ng-data/voices/zh").read_bytes() == b"zh"
    assert not (root / "tts/README.md").exists()
    assert set(json.loads((root / "manifest.json").read_text())["files"]) == {
        "tts/model.onnx", "tts/espeak-ng-data/voices/zh", "tts/espeak-ng-data/phontab", "tts/dict/jieba.dict.utf8"}
    models.verify_models(tmp_path)
    (root / "tts/espeak-ng-data/phontab").write_bytes(b"changed")
    with pytest.raises(ValueError):
        models.verify_models(tmp_path)


def test_rejects_archive_missing_folder_asset(tmp_path, monkeypatch):
    data = bundle({name: value for name, value in KOKORO.items() if not name.startswith("tts/dict")})
    monkeypatch.setattr(models, "ASSETS", [kokoro_asset(data)])
    serve(monkeypatch, {"https://example.test/kokoro": data})
    with pytest.raises(ValueError, match="Missing files"):
        models.install_models(tmp_path)
    assert not (tmp_path / ".battuta/speech-service").exists()


def install_previous_release(tmp_path, monkeypatch):
    """Install a SenseVoice + Pocket + voice.wav release, as shipped before Kokoro."""
    asr = archive("asr/model.onnx", b"asr")
    pocket = bundle({"pocket/encoder.onnx": b"pocket"})
    voice = bundle({"voice.wav": b"reference"})
    sensevoice = models.Asset("sensevoice", "https://example.test/asr", hashlib.sha256(asr).hexdigest(), ("asr/model.onnx",))
    monkeypatch.setattr(models, "ASSETS", [sensevoice,
        models.Asset("pocket", "https://example.test/pocket", hashlib.sha256(pocket).hexdigest(), ("pocket/encoder.onnx",)),
        models.Asset("voice", "https://example.test/voice", hashlib.sha256(voice).hexdigest(), ("voice.wav",))])
    serve(monkeypatch, {"https://example.test/asr": asr, "https://example.test/pocket": pocket, "https://example.test/voice": voice})
    models.install_models(tmp_path)
    return sensevoice


def test_upgrades_in_place_and_keeps_leftover_pocket_files(tmp_path, monkeypatch):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/speech-service"
    data = bundle(KOKORO)
    monkeypatch.setattr(models, "ASSETS", [sensevoice, kokoro_asset(data)])
    serve(monkeypatch, {"https://example.test/kokoro": data})  # SenseVoice is reused, not downloaded again
    with pytest.raises(ValueError):
        models.verify_models(tmp_path)
    models.install_models(tmp_path)
    for name, content in POCKET.items():
        assert (root / name).read_bytes() == content
    metadata = json.loads((root / "manifest.json").read_text())
    assert metadata["sources"] == {"sensevoice": sensevoice.sha256, "kokoro": kokoro_asset(data).sha256}
    assert not any(name.startswith("pocket/") or name == "voice.wav" for name in metadata["files"])
    assert "asr/model.onnx" in metadata["files"] and "tts/dict/jieba.dict.utf8" in metadata["files"]
    models.verify_models(tmp_path)
    (root / "pocket/encoder.onnx").write_bytes(b"leftovers are not checked")
    models.verify_models(tmp_path)
    monkeypatch.setattr(models, "download", lambda *args: pytest.fail("downloaded twice"))
    models.install_models(tmp_path)


def test_failed_upgrade_download_leaves_previous_install_intact(tmp_path, monkeypatch):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/speech-service"
    before = snapshot(root)
    monkeypatch.setattr(models, "ASSETS", [sensevoice, models.Asset("kokoro", "https://example.test/kokoro", "0" * 64, ("tts/model.onnx",))])
    serve(monkeypatch, {"https://example.test/kokoro": bundle(KOKORO)})
    with pytest.raises(ValueError, match="Checksum"):
        models.install_models(tmp_path)
    assert snapshot(root) == before
    assert list((tmp_path / ".battuta").iterdir()) == [root]


@pytest.mark.parametrize("damage", ["model", "manifest", "conflict"])
def test_upgrade_refuses_damaged_or_unknown_data(tmp_path, monkeypatch, damage):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/speech-service"
    if damage == "model":
        (root / "pocket/encoder.onnx").write_bytes(b"damaged")
    elif damage == "manifest":
        (root / "manifest.json").write_text("{")
    else:
        (root / "tts").mkdir()
        (root / "tts/model.onnx").write_bytes(b"someone else's file")
    before = snapshot(root)
    data = bundle(KOKORO)
    monkeypatch.setattr(models, "ASSETS", [sensevoice, kokoro_asset(data)])
    serve(monkeypatch, {"https://example.test/kokoro": data})
    with pytest.raises(ValueError, match="unknown"):
        models.install_models(tmp_path)
    assert snapshot(root) == before


def test_rejects_bad_download_without_installing(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ASSETS", [models.Asset("kokoro", "https://example.test/kokoro", "0" * 64, ("tts/model.onnx",))])
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(b"bad"))
    with pytest.raises(ValueError, match="Checksum"):
        models.install_models(tmp_path)
    assert not (tmp_path / ".battuta/speech-service").exists()


def test_interrupted_download_leaves_no_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ASSETS", [models.Asset("kokoro", "https://example.test/kokoro", "0" * 64, ("tts/model.onnx",))])

    def interrupted(url, target):
        target.write_bytes(b"partial")
        raise OSError("connection lost")

    monkeypatch.setattr(models, "download", interrupted)
    with pytest.raises(OSError, match="connection lost"):
        models.install_models(tmp_path)
    assert not (tmp_path / ".battuta/speech-service").exists()
    assert list((tmp_path / ".battuta").iterdir()) == []


def private_directory(root):
    target = root / ".battuta/speech-service"
    target.mkdir(parents=True)
    (target / "private").write_text("keep")


def symlinked_battuta(root):
    outside = root / "outside"
    outside.mkdir()
    (root / ".battuta").symlink_to(outside, target_is_directory=True)


@pytest.mark.parametrize("prepare", [private_directory, symlinked_battuta], ids=["unknown-existing-directory", "symlinked-battuta"])
def test_rejects_unsafe_install_root_without_touching_it(tmp_path, monkeypatch, prepare):
    prepare(tmp_path)
    monkeypatch.setattr(models, "ASSETS", [])
    before = {path: path.read_bytes() if path.is_file() else None for path in tmp_path.rglob("*")}
    with pytest.raises(ValueError):
        models.install_models(tmp_path)
    assert {path: path.read_bytes() if path.is_file() else None for path in tmp_path.rglob("*")} == before


def test_rejects_installed_model_from_different_release(tmp_path, monkeypatch):
    data = archive("model/model.onnx")
    asset = models.Asset("model", "https://example.test/model", hashlib.sha256(data).hexdigest(), ("model/model.onnx",))
    monkeypatch.setattr(models, "ASSETS", [asset])
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(data))
    models.install_models(tmp_path)
    monkeypatch.setattr(models, "ASSETS", [models.Asset("model", asset.url, "0" * 64, asset.files)])
    with pytest.raises(ValueError):
        models.verify_models(tmp_path)
