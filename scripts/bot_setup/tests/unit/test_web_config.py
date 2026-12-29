"""Battuta-owned web fetch settings: explicit updates of live files, create-only notices and profile contracts."""

import json
from pathlib import Path

import click
import pytest

from bot_setup.json_config import read_config
from bot_setup.manifest import load_profile
from bot_setup.web_config import OWNED_PATHS, WEB_CONFIG, report_create_only_web_config, update_live_web_config
from bot_setup.workers import copy_worker_profile
from skill_fixtures import write_manifest

REPO = Path(__file__).parents[4]

# Test-local fixture values. The repository profiles are checked only through the contracts at the end.
CARAVAN = {"url": "http://127.0.0.1:9/read", "method": "POST", "body": {"url": "{url}"}, "content": "text", "title": "title", "error": "error"}
TEMPLATE = {
    "fetchContent": {"userAgent": "fixture-agent"},
    "youtube": {"enabled": False},
    "fetchRouting": {"providers": ["http", "caravan"], "allowRemoteHostedProviders": True},
    "customFetchProviders": {"caravan": CARAVAN},
}
OWNER_FILE = {
    "fetchContent": {"userAgent": "old-agent", "timeoutMs": 5000},
    "youtube": {"enabled": True, "apiKey": "owner-key"},
    "fetchRouting": {"providers": ["http", "gemini"], "owner": "kept"},
    "customFetchProviders": {"other": {"url": "http://127.0.0.1:7/other"}},
    "ownerSetting": {"keep": True},
}
UPDATED = {
    "fetchContent": {"userAgent": "fixture-agent", "timeoutMs": 5000},
    "youtube": {"enabled": False, "apiKey": "owner-key"},
    "fetchRouting": {"providers": ["http", "caravan"], "owner": "kept", "allowRemoteHostedProviders": True},
    "customFetchProviders": {"other": {"url": "http://127.0.0.1:7/other"}, "caravan": CARAVAN},
    "ownerSetting": {"keep": True},
}
OWNED_KEYS = {".".join(path) for path in OWNED_PATHS}


def write_json(path: Path, data: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return path


def live_path(home: Path, bot: str) -> Path:
    return home / ".battuta/pi-bots" / bot / WEB_CONFIG


def write_env(root: Path, *worker_types: str) -> Path:
    path = root / ".env"
    path.write_text("".join(f"BATTUTA_WORKER_{number}_TYPE={kind}\n" for number, kind in enumerate(worker_types, start=1)))
    return path


@pytest.fixture
def checkout(tmp_path):
    """A checkout whose cos-bot and worker profiles seed web config from TEMPLATE. Private state lives under tmp_path/home."""
    root = tmp_path / "checkout"
    write_manifest(root / "bots/cos-bot", "cos", [])
    for kind in ("ml", "coder"):
        write_manifest(root / f"bots/worker-{kind}", "worker", [], kind)
    for profile in ("cos-bot", "worker-ml", "worker-coder"):
        write_json(root / "bots" / profile / WEB_CONFIG, TEMPLATE)
    return root


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def test_update_rewrites_owned_keys_and_keeps_every_other_setting(checkout, home):
    live = write_json(live_path(home, "worker-1"), OWNER_FILE)
    update_live_web_config(checkout, env_file=write_env(checkout, "ml"), home=home, apply=True)
    assert read_config(live) == UPDATED


def test_dry_run_lists_only_owned_keys_with_before_and_after_and_writes_nothing(checkout, home, capsys):
    live = write_json(live_path(home, "worker-1"), OWNER_FILE)
    before = live.read_bytes()
    update_live_web_config(checkout, env_file=write_env(checkout, "ml"), home=home, apply=False)
    out = capsys.readouterr().out.splitlines()
    assert live.read_bytes() == before
    changed = {line.split(":", 1)[0].strip() for line in out if line.startswith("  ")}
    assert changed == OWNED_KEYS
    assert any('"old-agent" -> "fixture-agent"' in line for line in out)


def test_repeated_update_finds_nothing_to_change(checkout, home, capsys):
    live = write_json(live_path(home, "worker-1"), OWNER_FILE)
    env = write_env(checkout, "ml")
    update_live_web_config(checkout, env_file=env, home=home, apply=True)
    capsys.readouterr()
    before = live.read_bytes()
    update_live_web_config(checkout, env_file=env, home=home, apply=True)
    assert live.read_bytes() == before
    assert not any(line.startswith(("+", "-")) for line in capsys.readouterr().out.splitlines())


def test_update_covers_cos_and_every_selected_worker_including_ml(checkout, home):
    lives = [write_json(live_path(home, bot), OWNER_FILE) for bot in ("cos-bot", "worker-1", "worker-2")]
    update_live_web_config(checkout, env_file=write_env(checkout, "ml", "coder"), home=home, apply=True)
    assert [read_config(path) for path in lives] == [UPDATED] * 3


def test_update_creates_no_live_file_where_setup_has_not_run(checkout, home):
    update_live_web_config(checkout, env_file=write_env(checkout, "ml"), home=home, apply=True)
    assert not live_path(home, "worker-1").exists()
    assert not live_path(home, "cos-bot").exists()


def test_update_refuses_a_non_object_owned_parent_before_writing_any_file(checkout, home):
    healthy = write_json(live_path(home, "cos-bot"), OWNER_FILE)
    broken = write_json(live_path(home, "worker-1"), {"youtube": "on"})
    before = [healthy.read_bytes(), broken.read_bytes()]
    with pytest.raises(click.ClickException, match="youtube"):
        update_live_web_config(checkout, env_file=write_env(checkout, "ml"), home=home, apply=True)
    assert [healthy.read_bytes(), broken.read_bytes()] == before


def test_update_refuses_a_template_without_every_owned_key(checkout, home):
    partial = {key: value for key, value in TEMPLATE.items() if key != "customFetchProviders"}
    write_json(checkout / "bots/worker-ml" / WEB_CONFIG, partial)
    live = write_json(live_path(home, "worker-1"), OWNER_FILE)
    before = live.read_bytes()
    with pytest.raises(click.ClickException, match="customFetchProviders.caravan"):
        update_live_web_config(checkout, env_file=write_env(checkout, "ml"), home=home, apply=True)
    assert live.read_bytes() == before


def test_create_only_notice_names_stale_owned_keys_and_leaves_the_file_alone(tmp_path, capsys):
    template = write_json(tmp_path / "profile" / WEB_CONFIG, TEMPLATE)
    live = write_json(tmp_path / "private" / WEB_CONFIG, OWNER_FILE)
    before = live.read_bytes()
    report_create_only_web_config(live, template)
    out = capsys.readouterr().out
    assert "fetchContent.userAgent" in out and "youtube.enabled" in out
    assert "timeoutMs" not in out
    assert live.read_bytes() == before


def test_create_only_notice_never_fails_setup_on_a_partial_profile(tmp_path, capsys):
    template = write_json(tmp_path / "profile" / WEB_CONFIG, {"fetchContent": {"userAgent": "fixture-agent"}})
    live = write_json(tmp_path / "private" / WEB_CONFIG, OWNER_FILE)
    report_create_only_web_config(live, template)
    out = capsys.readouterr().out
    assert "fetchContent.userAgent" in out
    assert "youtube.enabled" not in out


def test_create_only_stays_silent_when_owned_keys_match_the_profile(tmp_path, capsys):
    template = write_json(tmp_path / "profile" / WEB_CONFIG, TEMPLATE)
    live = write_json(tmp_path / "private" / WEB_CONFIG, UPDATED)
    report_create_only_web_config(live, template)
    assert capsys.readouterr().out == ""


def test_seeded_and_updated_web_configs_route_only_http_and_caravan(checkout, home):
    profile = checkout / "bots/worker-ml"
    (profile / "AGENTS.md").write_text("worker fixture")
    (profile / ".pi/settings.json").write_text("{}")
    write_json(profile / WEB_CONFIG, TEMPLATE)
    seeded = home / ".battuta/pi-bots/worker-2"
    copy_worker_profile(profile, seeded)
    assert read_config(seeded / WEB_CONFIG)["fetchRouting"]["providers"] == ["http", "caravan"]
    live = write_json(live_path(home, "worker-1"), OWNER_FILE)
    update_live_web_config(checkout, env_file=write_env(checkout, "ml", "ml"), home=home, apply=True)
    updated = read_config(live)
    assert updated["fetchRouting"]["providers"] == ["http", "caravan"]
    assert updated["fetchRouting"]["owner"] == "kept"
    assert updated["fetchContent"]["timeoutMs"] == 5000
    assert updated["ownerSetting"] == {"keep": True}


SHIPPED_WEB_CONFIGS = sorted((REPO / "bots").glob("*/.pi/web-search.json"))


@pytest.mark.parametrize("path", SHIPPED_WEB_CONFIGS, ids=lambda path: path.parents[1].name)
def test_shipped_web_config_places_each_owned_key_where_pi_web_access_reads_it(path):
    data = read_config(path)
    for owned in OWNED_PATHS:
        value = data
        for key in owned:
            assert isinstance(value, dict) and key in value, f"{'.'.join(owned)} is missing from {path}"
            value = value[key]
    # Only the user agent belongs under fetchContent; the other owned keys are ignored when nested there.
    assert set(data["fetchContent"]) == {"userAgent"}


@pytest.mark.parametrize("manifest", sorted((REPO / "bots").glob("*/bot.toml")), ids=lambda path: path.parent.name)
def test_every_bot_that_installs_the_fetch_tool_has_a_web_config_seed(manifest):
    name = manifest.parent.name
    role = "worker" if name.startswith("worker-") else name.removesuffix("-bot")
    if any(package.startswith("npm:pi-web-access@") for package in load_profile(manifest, role).packages.pi):
        assert (manifest.parent / WEB_CONFIG).is_file()
