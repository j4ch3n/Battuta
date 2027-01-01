"""Install instructions use the exact release assets and digests for each platform."""

import hashlib
from pathlib import Path

import click
import pytest

from battuta_packaging.instructions import render_instructions

ROOT = Path(__file__).resolve().parents[4]
TAG = "v0.3.4"
TOOL_VERSION = "0.3.4+g189e492"
RELEASE_URL = f"https://github.com/j4ch3n/Battuta/releases/download/{TAG}"
PACKAGES = ["battuta_project", "battuta_artifacts", "battuta_memory", "battuta_studio", "battuta_doc", "battuta_location", "battuta_herald", "battuta_colab", "battuta_marketing", "battuta_bot_setup", "battuta_packaging"]
HERALD_DRILLS_DIGEST = hashlib.sha256(b"herald-drills").hexdigest()


@pytest.fixture
def release(tmp_path):
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    lines = []
    for package in PACKAGES:
        name = f"{package}-{TOOL_VERSION}-py3-none-any.whl"
        digest = hashlib.sha256(name.encode()).hexdigest()
        lines.append(f"{digest}  {name}")
    (wheels / "python-tools-SHA256SUMS").write_text("\n".join(lines) + "\n")
    (wheels / "herald-drills.zip.sha256").write_text(f"{HERALD_DRILLS_DIGEST}  herald-drills.zip\n")
    archive = tmp_path / f"battuta-{TAG}-oracle-ampere-arm64.tar.gz"
    archive.write_bytes(b"archive bytes")
    return wheels, archive


def render(release, platform):
    wheels, archive = release
    return render_instructions(ROOT, platform, tag=TAG, tool_version=TOOL_VERSION, archive=archive, wheels_dir=wheels)


@pytest.mark.parametrize(
    "platform,expected,absent",
    [
        ("oracle-ampere", PACKAGES, []),
        ("raspberry-pi", ["battuta_project", "battuta_bot_setup", "battuta_packaging"], ["battuta_artifacts", "battuta_memory", "battuta_studio", "battuta_doc", "battuta_location", "battuta_herald", "battuta_colab", "battuta_marketing"]),
    ],
    ids=["oracle-ampere", "raspberry-pi"],
)
def test_each_bundle_lists_only_its_wheels_with_release_links_and_digests(release, platform, expected, absent):
    text = render(release, platform)
    for package in expected:
        name = f"{package}-{TOOL_VERSION}-py3-none-any.whl"
        assert f"{RELEASE_URL}/{name}" in text
        assert hashlib.sha256(name.encode()).hexdigest() in text
    for package in absent:
        assert f"{package}-{TOOL_VERSION}" not in text
    if platform == "oracle-ampere":
        assert f"{RELEASE_URL}/herald-drills.zip" in text
        assert HERALD_DRILLS_DIGEST in text
    else:
        assert f"{RELEASE_URL}/herald-drills.zip" not in text


@pytest.mark.parametrize("platform", ["oracle-ampere", "raspberry-pi"])
def test_archive_checksum_and_name_match_the_built_archive(release, platform):
    _, archive = release
    text = render(release, platform)
    assert archive.name in text
    assert hashlib.sha256(archive.read_bytes()).hexdigest() in text


def test_missing_wheel_digest_stops_rendering(release):
    wheels, _ = release
    sums = wheels / "python-tools-SHA256SUMS"
    sums.write_text("\n".join(line for line in sums.read_text().splitlines() if "battuta_memory" not in line) + "\n")
    with pytest.raises(click.ClickException, match="Missing wheel digest"):
        render(release, "oracle-ampere")


def test_main_bundle_names_studio_not_speech(release):
    text = render(release, "oracle-ampere")
    assert "battuta_studio-" in text and "battuta_speech" not in text
    assert "studio" in text.split("services and review")[1]


def test_missing_herald_drills_digest_stops_rendering(release):
    wheels, _ = release
    (wheels / "herald-drills.zip.sha256").unlink()
    with pytest.raises(click.ClickException, match="Missing Herald drills checksum"):
        render(release, "oracle-ampere")
