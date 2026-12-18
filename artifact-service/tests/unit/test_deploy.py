import json
from pathlib import Path

import pytest

import battuta_artifacts
from battuta_artifacts.deploy import (
    FORBIDDEN_KEYS,
    AccessSettings,
    Binding,
    access_settings_from_env,
    load_author_config,
    parse_jsonc,
    render_config,
    route_pattern,
    write_config,
)
from battuta_artifacts.registry import ArtifactError

STARTER = Path(battuta_artifacts.__file__).parent / "starters/private-app/api/wrangler.jsonc"
BASE_URL = "https://artifacts.example.com"
ACCESS = AccessSettings(team_domain="team.cloudflareaccess.com", aud="aud-secret-value")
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


def test_load_author_config_accepts_starter():
    config = load_author_config(STARTER)
    assert config["main"] == "src/index.ts"
    assert isinstance(config["compatibility_date"], str)


def test_route_pattern_uses_hostname_only():
    assert route_pattern("https://artifacts.example.com/base/", "my-app") == (
        "artifacts.example.com/artifacts/a/my-app/api/*"
    )


def test_route_pattern_rejects_url_without_hostname():
    with pytest.raises(ArtifactError):
        route_pattern("not-a-url", "my-app")


def test_render_config_deploy_sets_route_access_and_app_id():
    config = render_config(
        AUTHOR,
        slug="my-app",
        worker_name="battuta-app-my-app-api",
        bindings=BINDINGS + [Binding(binding="NOTES", service="battuta-gateway-notes")],
        mode="deploy",
        private_base_url=BASE_URL,
        access=ACCESS,
    )
    assert config["name"] == "battuta-app-my-app-api"
    assert config["workers_dev"] is False
    assert config["preview_urls"] is False
    assert config["routes"] == ["artifacts.example.com/artifacts/a/my-app/api/*"]
    assert config["vars"] == {"ACCESS_TEAM_DOMAIN": ACCESS.team_domain, "ACCESS_AUD": ACCESS.aud}
    assert len(config["services"]) == 2
    for service in config["services"]:
        assert service["props"]["appId"] == "my-app"
    assert config["main"] == AUTHOR["main"]


def test_render_config_preview_has_no_route_or_access_values():
    config = render_config(
        AUTHOR,
        slug="my-app",
        worker_name="battuta-app-my-app-api",
        bindings=BINDINGS,
        mode="preview",
    )
    assert "routes" not in config
    assert config["vars"] == {"ACCESS_MODE": "preview"}
    assert config["services"][0]["props"]["appId"] == "my-app-dev"
    assert config["workers_dev"] is False
    assert config["preview_urls"] is False
    assert ACCESS.aud not in json.dumps(config)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"private_base_url": None, "access": ACCESS},
        {"private_base_url": BASE_URL, "access": None},
    ],
)
def test_render_config_deploy_requires_base_url_and_access(kwargs):
    with pytest.raises(ArtifactError):
        render_config(AUTHOR, slug="my-app", worker_name="w", bindings=[], mode="deploy", **kwargs)


def test_render_config_unknown_mode_is_value_error():
    with pytest.raises(ValueError):
        render_config(AUTHOR, slug="my-app", worker_name="w", bindings=[], mode="production")


def test_write_config_writes_hidden_round_trip_file(tmp_path):
    config = {"name": "w", "main": "src/index.ts"}
    path = write_config(tmp_path, config)
    assert path == tmp_path / ".wrangler-battuta.jsonc"
    assert path.name.startswith(".")
    assert json.loads(path.read_text(encoding="utf-8")) == config


@pytest.mark.parametrize("missing", ["team", "aud"])
def test_access_settings_from_env_requires_both_values(monkeypatch, missing):
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN", "team.cloudflareaccess.com")
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD", "aud-value")
    var = {
        "team": "BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN",
        "aud": "BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD",
    }[missing]
    monkeypatch.delenv(var)
    with pytest.raises(ArtifactError, match=var):
        access_settings_from_env()


@pytest.mark.parametrize("value", ["https://team.cloudflareaccess.com", "team.cloudflareaccess.com/path"])
def test_access_settings_from_env_rejects_team_domain_with_scheme_or_path(monkeypatch, value):
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN", value)
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD", "aud-value")
    with pytest.raises(ArtifactError):
        access_settings_from_env()


def test_access_settings_from_env_returns_values(monkeypatch):
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_ACCESS_TEAM_DOMAIN", "team.cloudflareaccess.com")
    monkeypatch.setenv("BATTUTA_PRIVATE_ARTIFACT_ACCESS_AUD", "aud-value")
    assert access_settings_from_env() == AccessSettings(team_domain="team.cloudflareaccess.com", aud="aud-value")
