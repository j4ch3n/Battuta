import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from battuta_packaging import speech_models as models


def archive(name, content=b"weights", kind=tarfile.REGTYPE, mode="w:bz2"):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode=mode) as tar:
        entry = tarfile.TarInfo(name)
        entry.type = kind
        if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            entry.linkname = "../../outside"
        else:
            entry.size = len(content)
        tar.addfile(entry, io.BytesIO(content) if kind == tarfile.REGTYPE else None)
    return result.getvalue()


@pytest.mark.parametrize("mode", ["w:bz2", "w:gz"], ids=["bz2", "gzip"])
def test_install_reuses_verified_assets(tmp_path, monkeypatch, mode):
    data = archive("model/model.onnx", mode=mode)
    assets = [models.Asset("model", "https://example.test/model", hashlib.sha256(data).hexdigest(), ("model/model.onnx",))]
    monkeypatch.setattr(models, "ASSETS", assets)
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(data))
    models.install_models(tmp_path)
    assert (tmp_path / ".battuta/studio-service/models/model/model.onnx").read_bytes() == b"weights"
    monkeypatch.setattr(models, "download", lambda *args: pytest.fail("downloaded twice"))
    models.install_models(tmp_path)


@pytest.mark.parametrize("name,kind", [("../escape", tarfile.REGTYPE), ("/absolute", tarfile.REGTYPE), ("model/../../escape", tarfile.REGTYPE), ("model/link", tarfile.SYMTYPE)],
                         ids=["parent-traversal", "absolute-path", "nested-traversal", "symlink-member"])
def test_rejects_unsafe_archives(tmp_path, monkeypatch, name, kind):
    data = archive(name, kind=kind)
    monkeypatch.setattr(models, "ASSETS", [models.Asset("model", "https://example.test/model", hashlib.sha256(data).hexdigest(), (name,))])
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


KOKORO = {"tts": None, "tts/model.onnx": b"model", "tts/voices.bin": b"voices", "tts/README.md": b"skip"}
POCKET = {"pocket/encoder.onnx": b"pocket", "voice.wav": b"RIFF...reference"}


def kokoro_asset(data):
    return models.Asset("kokoro", "https://example.test/kokoro", hashlib.sha256(data).hexdigest(), ("tts/model.onnx", "tts/voices.bin"))


def serve(monkeypatch, payloads):
    def download(url, target):
        target.write_bytes(payloads[url])
    monkeypatch.setattr(models, "download", download)


def snapshot(root):
    return {path: path.read_bytes() if path.is_file() else None for path in root.rglob("*")}


def install_previous_release(tmp_path, monkeypatch):
    """Lay out a SenseVoice + Pocket + raw voice.wav release, as shipped before Kokoro."""
    asr = archive("asr/model.onnx", b"asr")
    pocket = bundle({"pocket/encoder.onnx": POCKET["pocket/encoder.onnx"]})
    sensevoice = models.Asset("sensevoice", "https://example.test/asr", hashlib.sha256(asr).hexdigest(), ("asr/model.onnx",))
    monkeypatch.setattr(models, "ASSETS", [sensevoice,
        models.Asset("pocket", "https://example.test/pocket", hashlib.sha256(pocket).hexdigest(), ("pocket/encoder.onnx",))])
    serve(monkeypatch, {"https://example.test/asr": asr, "https://example.test/pocket": pocket})
    models.install_models(tmp_path)
    # The voice asset was a raw download stored as-is, which this release can no longer install.
    root = tmp_path / ".battuta/studio-service/models"
    wav = POCKET["voice.wav"]
    (root / "voice.wav").write_bytes(wav)
    metadata = json.loads((root / "manifest.json").read_text())
    metadata["sources"]["voice"] = metadata["files"]["voice.wav"] = hashlib.sha256(wav).hexdigest()
    (root / "manifest.json").write_text(json.dumps(metadata))
    return sensevoice


def offer_kokoro(monkeypatch, sensevoice):
    data = bundle(KOKORO)
    monkeypatch.setattr(models, "ASSETS", [sensevoice, kokoro_asset(data)])
    serve(monkeypatch, {"https://example.test/kokoro": data})  # SenseVoice is reused, not downloaded again
    return data


def test_upgrades_in_place_and_keeps_leftover_pocket_files(tmp_path, monkeypatch):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/studio-service/models"
    data = offer_kokoro(monkeypatch, sensevoice)
    with pytest.raises(ValueError):
        models.verify_models(tmp_path)
    models.install_models(tmp_path)
    for name, content in POCKET.items():
        assert (root / name).read_bytes() == content
    metadata = json.loads((root / "manifest.json").read_text())
    assert metadata["sources"] == {"sensevoice": sensevoice.sha256, "kokoro": kokoro_asset(data).sha256}
    assert not any(name.startswith("pocket/") or name == "voice.wav" for name in metadata["files"])
    assert "asr/model.onnx" in metadata["files"] and "tts/voices.bin" in metadata["files"]
    models.verify_models(tmp_path)
    (root / "pocket/encoder.onnx").write_bytes(b"leftovers are not checked")
    models.verify_models(tmp_path)
    monkeypatch.setattr(models, "download", lambda *args: pytest.fail("downloaded twice"))
    models.install_models(tmp_path)


def test_failed_upgrade_download_leaves_previous_install_intact(tmp_path, monkeypatch):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/studio-service/models"
    before = snapshot(root)
    monkeypatch.setattr(models, "ASSETS", [sensevoice, models.Asset("kokoro", "https://example.test/kokoro", "0" * 64, ("tts/model.onnx",))])
    serve(monkeypatch, {"https://example.test/kokoro": bundle(KOKORO)})
    with pytest.raises(ValueError, match="Checksum"):
        models.install_models(tmp_path)
    assert snapshot(root) == before
    assert list((tmp_path / ".battuta/studio-service").iterdir()) == [root]


def upgrade_with_changed_leftover(tmp_path, monkeypatch, leftover, change):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/studio-service/models"
    change(root / leftover)
    offer_kokoro(monkeypatch, sensevoice)
    models.install_models(tmp_path)
    models.verify_models(tmp_path)
    for name, content in POCKET.items():
        if name != leftover:
            assert (root / name).read_bytes() == content
    files = json.loads((root / "manifest.json").read_text())["files"]
    assert not any(name.startswith("pocket/") or name == "voice.wav" for name in files)
    return root / leftover


@pytest.mark.parametrize("leftover", ["pocket/encoder.onnx", "voice.wav"])
def test_upgrade_tolerates_deleted_leftover(tmp_path, monkeypatch, leftover):
    assert not upgrade_with_changed_leftover(tmp_path, monkeypatch, leftover, Path.unlink).exists()


@pytest.mark.parametrize("leftover", ["pocket/encoder.onnx", "voice.wav"])
def test_upgrade_tolerates_edited_leftover(tmp_path, monkeypatch, leftover):
    edited = upgrade_with_changed_leftover(tmp_path, monkeypatch, leftover, lambda path: path.write_bytes(b"edited"))
    assert edited.read_bytes() == b"edited"


def test_upgrade_refuses_damaged_kept_file(tmp_path, monkeypatch):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/studio-service/models"
    (root / "asr/model.onnx").write_bytes(b"damaged")
    before = snapshot(root)
    offer_kokoro(monkeypatch, sensevoice)
    with pytest.raises(ValueError, match="unknown"):
        models.install_models(tmp_path)
    assert snapshot(root) == before


@pytest.mark.parametrize("damage", ["manifest", "conflict"])
def test_upgrade_refuses_unknown_data(tmp_path, monkeypatch, damage):
    sensevoice = install_previous_release(tmp_path, monkeypatch)
    root = tmp_path / ".battuta/studio-service/models"
    if damage == "manifest":
        (root / "manifest.json").write_text("{")
    else:
        (root / "tts").mkdir()
        (root / "tts/model.onnx").write_bytes(b"someone else's file")
    before = snapshot(root)
    offer_kokoro(monkeypatch, sensevoice)
    with pytest.raises(ValueError, match="unknown"):
        models.install_models(tmp_path)
    assert snapshot(root) == before


def test_rejects_bad_download_without_installing(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ASSETS", [models.Asset("kokoro", "https://example.test/kokoro", "0" * 64, ("tts/model.onnx",))])
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(b"bad"))
    with pytest.raises(ValueError, match="Checksum"):
        models.install_models(tmp_path)
    assert not (tmp_path / ".battuta/studio-service/models").exists()


def test_interrupted_download_leaves_no_installation(tmp_path, monkeypatch):
    monkeypatch.setattr(models, "ASSETS", [models.Asset("kokoro", "https://example.test/kokoro", "0" * 64, ("tts/model.onnx",))])

    def interrupted(url, target):
        target.write_bytes(b"partial")
        raise OSError("connection lost")

    monkeypatch.setattr(models, "download", interrupted)
    with pytest.raises(OSError, match="connection lost"):
        models.install_models(tmp_path)
    assert not (tmp_path / ".battuta/studio-service/models").exists()
    assert list((tmp_path / ".battuta/studio-service").iterdir()) == []


def private_directory(root):
    target = root / ".battuta/studio-service/models"
    target.mkdir(parents=True)
    (target / "private").write_text("keep")


def symlinked_battuta(root):
    outside = root / "outside"
    outside.mkdir()
    (root / ".battuta").symlink_to(outside, target_is_directory=True)


def symlinked_studio(root):
    outside = root / "outside"
    outside.mkdir()
    (root / ".battuta").mkdir()
    (root / ".battuta/studio-service").symlink_to(outside, target_is_directory=True)


@pytest.mark.parametrize("prepare", [private_directory, symlinked_battuta, symlinked_studio], ids=["unknown-existing-directory", "symlinked-battuta", "symlinked-studio"])
def test_rejects_unsafe_install_root_without_touching_it(tmp_path, monkeypatch, prepare):
    prepare(tmp_path)
    monkeypatch.setattr(models, "ASSETS", [])
    before = {path: path.read_bytes() if path.is_file() else None for path in tmp_path.rglob("*")}
    with pytest.raises(ValueError):
        models.install_models(tmp_path)
    assert {path: path.read_bytes() if path.is_file() else None for path in tmp_path.rglob("*")} == before


def test_verify_requires_provisioned_studio_models(tmp_path):
    (tmp_path / ".battuta/studio-service").mkdir(parents=True)
    with pytest.raises(ValueError, match="missing or invalid"):
        models.verify_models(tmp_path)


def test_rejects_installed_model_from_different_release(tmp_path, monkeypatch):
    data = archive("model/model.onnx")
    asset = models.Asset("model", "https://example.test/model", hashlib.sha256(data).hexdigest(), ("model/model.onnx",))
    monkeypatch.setattr(models, "ASSETS", [asset])
    monkeypatch.setattr(models, "download", lambda url, target: target.write_bytes(data))
    models.install_models(tmp_path)
    monkeypatch.setattr(models, "ASSETS", [models.Asset("model", asset.url, "0" * 64, asset.files)])
    with pytest.raises(ValueError):
        models.verify_models(tmp_path)
