"""Environment-file syntax supported by bot configuration commands."""

from pathlib import Path

import click
import pytest

from bot_setup.env import read_env


@pytest.mark.parametrize("assignment,expected", [
    ("TOKEN=abc # rotated", "abc"),
    ('TOKEN="abc # literal" # comment', "abc # literal"),
    ("TOKEN='abc#literal'", "abc#literal"),
    ("TOKEN=abc#literal", "abc#literal"),
    ("export TOKEN='abc def'", "abc def"),
    ("TOKEN= # unset", ""),
], ids=["trailing-comment", "quoted-hash-then-comment", "single-quoted-hash", "unquoted-hash", "export-quoted-space", "empty-with-comment"])
def test_assignment_quotes_exports_and_comment_handling(tmp_path, assignment, expected):
    path = tmp_path / ".env"
    path.write_text("# heading\n\n" + assignment + "\n")
    assert read_env(path) == {"TOKEN": expected}


def _comment_above(lines: list[str], key: str) -> str:
    index = lines.index(key)
    block = []
    for line in reversed(lines[:index]):
        if not line.startswith("#"):
            break
        block.insert(0, line)
    return " ".join(block)


def test_example_declares_an_empty_caravan_proxy_entry_with_its_private_file():
    example = Path(__file__).parents[4] / ".env.example"
    comment = _comment_above(example.read_text().splitlines(), "BATTUTA_CARAVAN_PROXY_URL=")
    assert "~/.battuta/.env.caravan" in comment and "0600" in comment and ".env.prod" in comment
    assert read_env(example)["BATTUTA_CARAVAN_PROXY_URL"] == ""


def test_release_setup_keeps_the_caravan_proxy_in_its_private_file():
    text = (Path(__file__).parents[4] / "RELEASE.md").read_text()
    assert "~/.battuta/.env.caravan" in text and "0600" in text


def test_invalid_quoting_reports_file_without_echoing_secret(tmp_path):
    path = tmp_path / ".env"
    path.write_text('TOKEN="private-token\n')
    with pytest.raises(click.ClickException) as caught:
        read_env(path)
    assert str(path) in str(caught.value)
    assert "private-token" not in str(caught.value)
