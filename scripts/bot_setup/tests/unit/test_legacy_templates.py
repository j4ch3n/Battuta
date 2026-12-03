"""Upgrade cleanup of the legacy Battuta-shipped worker Claude delegate templates."""

import hashlib
import shutil
from pathlib import Path

import click
import pytest

from bot_setup.files import prepare_files
from bot_setup.legacy_templates import LEGACY_CLAUDE_DIR, LEGACY_TEMPLATES, remove_legacy_claude_templates
from bot_setup.manifest import FileRule

FIXTURES = Path(__file__).parents[1] / "fixtures/legacy_claude"
LEGACY_FILES = {
    "implement.md": FIXTURES / "implement.md",
    "plan.md": FIXTURES / "plan.md",
    "research.md": FIXTURES / "research.md",
    "review.md": FIXTURES / "review.md",
}
REVIEW_VARIANTS = sorted((FIXTURES / "review-variants").glob("*.md"))


def legacy_dir(private: Path) -> Path:
    return private / LEGACY_CLAUDE_DIR


def seed_legacy(private: Path, files: dict[str, bytes]) -> Path:
    directory = legacy_dir(private)
    directory.mkdir(parents=True)
    for name, content in files.items():
        (directory / name).write_bytes(content)
    return directory


def test_committed_digests_match_fixture_bytes():
    """The matcher's digest table must equal the bytes the fixtures were taken from git with."""
    for name, path in LEGACY_FILES.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() in LEGACY_TEMPLATES[name]
    assert {f.name for f in REVIEW_VARIANTS} == {"796bd2b.md", "fb7fa4b.md", "3504ccb.md"}
    for variant in REVIEW_VARIANTS:
        assert hashlib.sha256(variant.read_bytes()).hexdigest() in LEGACY_TEMPLATES["review.md"]


def test_exact_legacy_templates_are_removed_and_empty_dir_goes(tmp_path):
    private = tmp_path / "private"
    seed_legacy(private, {name: path.read_bytes() for name, path in LEGACY_FILES.items()})

    result = remove_legacy_claude_templates(private)

    assert sorted(p.name for p in result.removed) == sorted(LEGACY_FILES)
    assert result.preserved == []
    assert result.directory_removed is True
    assert not legacy_dir(private).exists()


@pytest.mark.parametrize("variant", REVIEW_VARIANTS, ids=lambda p: p.stem)
def test_every_shipped_review_variant_is_removed(tmp_path, variant):
    private = tmp_path / "private"
    seed_legacy(private, {"review.md": variant.read_bytes()})

    result = remove_legacy_claude_templates(private)

    assert [p.name for p in result.removed] == ["review.md"]
    assert not legacy_dir(private).exists()


def test_modified_legacy_name_is_preserved_with_warning(tmp_path, capsys):
    private = tmp_path / "private"
    edited = LEGACY_FILES["review.md"].read_bytes() + b"\nLOCAL NOTE\n"
    directory = seed_legacy(private, {"review.md": edited, "implement.md": LEGACY_FILES["implement.md"].read_bytes()})

    result = remove_legacy_claude_templates(private)

    assert [p.name for p in result.removed] == ["implement.md"]
    assert (directory / "review.md").read_bytes() == edited
    assert directory.is_dir() and result.directory_removed is False
    err = capsys.readouterr().err
    assert "review.md differs from every shipped legacy template; preserved for review" in err


def test_unrelated_and_custom_files_are_preserved_with_warning(tmp_path, capsys):
    private = tmp_path / "private"
    directory = seed_legacy(private, {
        "mine.md": b"my own template",
        "notes.txt": b"keep me",
        "plan.md": LEGACY_FILES["plan.md"].read_bytes(),
    })

    result = remove_legacy_claude_templates(private)

    assert [p.name for p in result.removed] == ["plan.md"]
    assert sorted(p.name for p in directory.iterdir()) == ["mine.md", "notes.txt"]
    err = capsys.readouterr().err
    assert "mine.md is not a known Battuta template; preserved for review" in err
    assert "notes.txt is not a known Battuta template; preserved for review" in err


def test_subdirectory_inside_legacy_dir_is_preserved(tmp_path, capsys):
    private = tmp_path / "private"
    directory = seed_legacy(private, {})
    (directory / "nested").mkdir()

    result = remove_legacy_claude_templates(private)

    assert (directory / "nested").is_dir()
    assert result.directory_removed is False
    assert "is not a regular file; preserved" in capsys.readouterr().err


def test_legacy_dir_that_is_a_file_is_left_in_place(tmp_path, capsys):
    private = tmp_path / "private"
    (private / ".pi/delegate/templates").mkdir(parents=True)
    (private / LEGACY_CLAUDE_DIR).write_text("stray file")

    result = remove_legacy_claude_templates(private)

    assert (private / LEGACY_CLAUDE_DIR).read_text() == "stray file"
    assert result.removed == []
    assert "is not a directory; left in place for review" in capsys.readouterr().err


def test_symlink_entry_named_like_legacy_is_preserved_and_target_untouched(tmp_path, capsys):
    private = tmp_path / "private"
    outside = tmp_path / "outside.md"
    outside.write_bytes(LEGACY_FILES["implement.md"].read_bytes())
    directory = seed_legacy(private, {})
    (directory / "implement.md").symlink_to(outside)

    result = remove_legacy_claude_templates(private)

    assert (directory / "implement.md").is_symlink()
    assert outside.read_bytes() == LEGACY_FILES["implement.md"].read_bytes()
    assert result.removed == []
    assert "is a symlink; preserved and not followed" in capsys.readouterr().err


def test_symlinked_legacy_dir_is_refused(tmp_path):
    private = tmp_path / "private"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "implement.md").write_bytes(LEGACY_FILES["implement.md"].read_bytes())
    (private / ".pi/delegate/templates").mkdir(parents=True)
    (private / LEGACY_CLAUDE_DIR).symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(click.ClickException, match="Refusing symlink path"):
        remove_legacy_claude_templates(private)
    assert (elsewhere / "implement.md").exists()


def test_symlinked_templates_parent_is_refused(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    redirect = tmp_path / "redirect"
    (redirect / "claude").mkdir(parents=True)
    (redirect / "claude/implement.md").write_bytes(LEGACY_FILES["implement.md"].read_bytes())
    (private / ".pi/delegate").mkdir(parents=True)
    (private / ".pi/delegate/templates").symlink_to(redirect, target_is_directory=True)

    with pytest.raises(click.ClickException, match="Refusing symlink path"):
        remove_legacy_claude_templates(private)
    assert (redirect / "claude/implement.md").exists()


def test_idempotent_on_fresh_and_clean_homes(tmp_path, capsys):
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert remove_legacy_claude_templates(fresh).removed == []
    assert not (fresh / ".pi").exists()

    private = tmp_path / "private"
    seed_legacy(private, {name: path.read_bytes() for name, path in LEGACY_FILES.items()})
    first = remove_legacy_claude_templates(private)
    second = remove_legacy_claude_templates(private)

    assert len(first.removed) == 4 and first.directory_removed
    assert second.removed == [] and second.preserved == [] and second.directory_removed is False
    assert "warning" not in capsys.readouterr().err


def test_upgrade_from_legacy_layout_lets_shared_templates_land(tmp_path):
    """After cleanup, setup's create-only copy writes the shared templates into the private home."""
    source = tmp_path / "source"
    source.mkdir()
    for name in ("implement.md", "plan.md"):
        (source / name).write_text(f"shared {name}")
    private = tmp_path / "private"
    seed_legacy(private, {name: path.read_bytes() for name, path in LEGACY_FILES.items()})
    rules = [
        FileRule.model_validate({
            "operation": "copy",
            "sources": [{"root": "profile", "path": f".pi/delegate/templates/{name}"}],
            "target": f".pi/delegate/templates/{name}",
            "destination": "private",
            "policy": "create-only",
        })
        for name in ("implement.md", "plan.md")
    ]
    profile = tmp_path / "profile"
    (profile / ".pi/delegate/templates").mkdir(parents=True)
    for name in ("implement.md", "plan.md"):
        shutil.copy(source / name, profile / ".pi/delegate/templates" / name)

    remove_legacy_claude_templates(private)
    prepare_files(tmp_path, profile, private, rules)

    assert (private / ".pi/delegate/templates/implement.md").read_text() == "shared implement.md"
    assert (private / ".pi/delegate/templates/plan.md").read_text() == "shared plan.md"
    assert not legacy_dir(private).exists()
