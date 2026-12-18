import json
from pathlib import Path

import pytest

import battuta_artifacts
from battuta_artifacts.deploy import (
    FORBIDDEN_KEYS,
    Binding,
    load_author_config,
    parse_jsonc,
    render_config,
    write_config,
)
from battuta_artifacts.registry import ArtifactError

STARTER = Path(battuta_artifacts.__file__).parent / "starters/private-app/api/wrangler.jsonc"
AUTHOR = {"main": "src/index.ts", "compatibility_date": "2026-12-16"}
BINDINGS = [Binding(binding="GDRIVE", service="battuta-gateway-gdrive")]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"a": 1 // trailing comment\n}', {"a": 1}),
        ('{/* block\n comment */ "a": 1}', {"a": 1}),
        ('{"a": [1, 2,], "b": {"c": 3,},}', {"a": [1, 2], "b": {"c": 3}}),
        ('{"url": "https://x.example/a//b"}', {"url": "https://x.example/a//b"}),
        ('{"s": "/* not a comment */, ]"}', {"s": "/* not a comment */, ]"}),
        ('{"q": "say \\"hi\\" // still string"}', {"q": 'say "hi" // still string'}),
    ],
)
def test_parse_jsonc_handles_comments_and_trailing_commas(text, expected):
    assert parse_jsonc(text) == expected


@pytest.mark.parametrize("text", ["[1, 2]", '"text"', "{not json"])
def test_parse_jsonc_rejects_non_object_or_invalid(text):
    with pytest.raises(ArtifactError):
        parse_jsonc(text)


@pytest.mark.parametrize("key", FORBIDDEN_KEYS)
def test_load_author_config_rejects_forbidden_keys(tmp_path, key):
    path = tmp_path / "wrangler.jsonc"
    path.write_text(json.dumps({**AUTHOR, key: "x"}), encoding="utf-8")
    with pytest.raises(ArtifactError, match=key):
        load_author_config(path)


@pytest.mark.parametrize("missing", ["main", "compatibility_date"])
def test_load_author_config_requires_main_and_compatibility_date(tmp_path, missing):
    path = tmp_path / "wrangler.jsonc"
    path.write_text(json.dumps({k: v for k, v in AUTHOR.items() if k != missing}), encoding="utf-8")
    with pytest.raises(ArtifactError):
        load_author_config(path)


def test_load_author_config_keeps_author_vars():
    author = {**AUTHOR, "vars": {"GREETING": "hi"}}
    config = render_config(author, slug="my-app", worker_name="w", bindings=[], mode="preview")
    assert config["vars"] == {"GREETING": "hi"}


def test_load_author_config_accepts_starter():
    config = load_author_config(STARTER)
    assert config["main"] == "src/index.ts"
    assert isinstance(config["compatibility_date"], str)


def test_render_config_preview_has_no_route_or_injected_vars():
    config = render_config(
        AUTHOR,
        slug="my-app",
        worker_name="battuta-app-my-app-api",
        bindings=BINDINGS,
        mode="preview",
    )
    assert "routes" not in config
    assert "vars" not in config
    assert config["services"][0]["props"]["appId"] == "my-app-dev"
    assert config["workers_dev"] is False
    assert config["preview_urls"] is False


def test_render_config_unknown_mode_is_value_error():
    with pytest.raises(ValueError):
        render_config(AUTHOR, slug="my-app", worker_name="w", bindings=[], mode="production")


def test_write_config_writes_hidden_round_trip_file(tmp_path):
    config = {"name": "w", "main": "src/index.ts"}
    path = write_config(tmp_path, config)
    assert path == tmp_path / ".wrangler-battuta.jsonc"
    assert path.name.startswith(".")
    assert json.loads(path.read_text(encoding="utf-8")) == config
