"""Installers must obtain exact runtime requirements from wheel metadata alone."""

from pathlib import Path
import tomllib

import click
import pytest

from battuta_packaging import wheel_metadata as wheels


def test_release_requirements_pin_closure_and_internal_urls():
    result = wheels.release_requirements('click==8.1.8\ngql[httpx]==4.4.0 ; python_version >= "3.12"\nbattuta-project==0.1\n', release_url="https://github.com/example/repo/releases/download/v1.2.3", tool_version="1.2.3+gabc1234")
    assert "click==8.1.8" in result
    assert any('gql[httpx]==4.4.0' in value and "python_version" in value for value in result)
    assert "battuta-project @ https://github.com/example/repo/releases/download/v1.2.3/battuta_project-1.2.3+gabc1234-py3-none-any.whl" in result


def test_commit_pinned_git_source_is_kept():
    line = "agent-memory-core @ git+https://github.com/tigerless-labs/agent-memory@2648ba02d3c0364f9787f0e8fb49f69f47d2e3f7#subdirectory=packages/core"
    assert wheels.release_requirements(line, release_url="https://example.com/v1.2.3", tool_version="1.2.3") == [line]


@pytest.mark.parametrize("requirement", ["click>=8", "click", "-e ../source", "thing @ file:///source", "thing @ https://example.com/unknown.whl", "click==8.*",
                                         "thing @ git+https://github.com/example/thing@main", "thing @ git+https://github.com/example/thing@2648ba02",
                                         "thing @ git+https://github.com/example/thing", "thing @ git+https://github.com/example/thing@v1.0.0"],
                         ids=["range", "bare", "editable", "file-url", "unknown-wheel-url", "wildcard", "git-branch", "git-short-sha", "git-no-ref", "git-tag"])
def test_unpinned_or_local_requirements_fail(requirement):
    with pytest.raises(click.ClickException):
        wheels.release_requirements(requirement, release_url="https://example.com/v1.2.3", tool_version="1.2.3+gabc1234")


def test_marketing_wheel_is_registered_and_keeps_adloop_commit_pin():
    project = Path(__file__).resolve().parents[4] / wheels.PROJECTS["battuta-marketing"]
    assert tomllib.loads((project / "pyproject.toml").read_text())["project"]["name"] == "battuta-marketing"
    adloop = "adloop @ git+https://github.com/kLOsk/adloop@4b28b20a37d59079885aa37cd806625578b40b4d"
    assert wheels.release_requirements(adloop, release_url="https://example.com/v1.2.3", tool_version="1.2.3") == [adloop]


def test_internal_wheel_pin_conflicts_fail_closed():
    with pytest.raises(click.ClickException, match="lockfiles disagree"):
        wheels.check_internal_pins({"battuta-project": ["click==8.1.8"], "battuta-artifacts": ["click==8.2.0", "battuta-project @ https://example.com/project.whl"]})


def test_build_herald_drills_packs_drills_and_writes_sha256(tmp_path):
    import hashlib
    import zipfile

    source = tmp_path / "source"
    drill = source / "herald-service/drills/sample-drill"
    (drill / "__pycache__").mkdir(parents=True)
    (drill / "__pycache__/drill.cpython-312.pyc").write_bytes(b"pyc")
    (drill / "manifest.toml").write_text('kind = "prompt"\ndescription = "sample"\n')
    (drill / "prompt.md").write_text("Hello\n")

    output = tmp_path / "assets"
    archive = wheels.build_herald_drills(source, output)
    assert archive == output / "herald-drills.zip"
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert (output / "herald-drills.zip.sha256").read_text() == f"{digest}  herald-drills.zip\n"
    with zipfile.ZipFile(archive) as zf:
        assert sorted(zf.namelist()) == ["sample-drill/manifest.toml", "sample-drill/prompt.md"]


def test_build_herald_drills_rejects_symlinks(tmp_path):
    source = tmp_path / "source"
    drill = source / "herald-service/drills/sample-drill"
    drill.mkdir(parents=True)
    (drill / "manifest.toml").write_text('kind = "prompt"\ndescription = "sample"\n')
    secret = tmp_path / "secret.txt"
    secret.write_text("secret")
    (drill / "prompt.md").symlink_to(secret)

    with pytest.raises(click.ClickException, match="symlinks"):
        wheels.build_herald_drills(source, tmp_path / "assets")
