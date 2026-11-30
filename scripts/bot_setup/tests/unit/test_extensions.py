"""Profile extension selections must be safe and reproducible."""

from pathlib import Path

import click
import pytest

from bot_setup.extensions import prepare_source_extensions, profile_settings
from bot_setup.manifest import Extension, load_profile, parse_manifest


def test_prepares_and_reconciles_only_owned_links(tmp_path: Path):
    source = tmp_path / "mail/index.ts"
    source.parent.mkdir()
    source.write_text("export default () => {}")
    bot = tmp_path / "bots/manager-bot"
    entry = Extension(name="mail", source="mail/index.ts")
    prepare_source_extensions(tmp_path, bot, [entry])
    link = bot / ".pi/extensions/mail.ts"
    assert link.is_symlink()
    assert link.resolve() == source
    prepare_source_extensions(tmp_path, bot, [entry])
    custom = link.parent / "custom.ts"
    custom.write_text("custom")
    prepare_source_extensions(tmp_path, bot, [])
    assert not link.exists()
    assert custom.read_text() == "custom"


@pytest.mark.parametrize("kind", ["custom-file", "matching-unowned-link"])
def test_unowned_extension_entry_is_never_overwritten_or_adopted(tmp_path: Path, kind):
    source = tmp_path / "mail/index.ts"
    source.parent.mkdir()
    source.write_text("source")
    bot = tmp_path / "bots/manager-bot"
    target = bot / ".pi/extensions/mail.ts"
    target.parent.mkdir(parents=True)
    if kind == "custom-file":
        target.write_text("custom")
    else:
        target.symlink_to("../../../../mail/index.ts")
    with pytest.raises(click.ClickException):
        prepare_source_extensions(tmp_path, bot, [Extension(name="mail", source="mail/index.ts")])
    assert target.is_symlink() == (kind == "matching-unowned-link")
    assert target.read_text() == ("custom" if kind == "custom-file" else "source")
    assert not (bot / ".pi/battuta-extensions.json").exists()


def test_manifest_source_edit_updates_only_the_unchanged_managed_link(tmp_path: Path):
    source = tmp_path / "mail/index.ts"
    source.parent.mkdir()
    source.write_text("source")
    other = source.with_name("other.ts")
    other.write_text("other")
    bot = tmp_path / "bots/manager-bot"
    prepare_source_extensions(tmp_path, bot, [Extension(name="mail", source="mail/index.ts")])
    prepare_source_extensions(tmp_path, bot, [Extension(name="mail", source="mail/other.ts")])
    link = bot / ".pi/extensions/mail.ts"
    assert link.resolve() == other
    link.unlink()
    link.symlink_to(source)
    with pytest.raises(click.ClickException):
        prepare_source_extensions(tmp_path, bot, [Extension(name="mail", source="mail/index.ts")])
    assert link.resolve() == source


def test_undiscoverable_mjs_source_is_rejected():
    with pytest.raises(ValueError):
        Extension(name="mail", source="mail/index.mjs")


def test_missing_selection_does_not_remove_previously_owned_link(tmp_path: Path):
    source = tmp_path / "mail/index.ts"
    source.parent.mkdir()
    source.write_text("source")
    bot = tmp_path / "bots/manager-bot"
    prepare_source_extensions(tmp_path, bot, [Extension(name="mail", source="mail/index.ts")])
    with pytest.raises(click.ClickException):
        prepare_source_extensions(tmp_path, bot, [Extension(name="other", source="missing.ts")])
    assert (bot / ".pi/extensions/mail.ts").resolve() == source


@pytest.mark.parametrize("name", ["../escape", "Upper", "space name"], ids=["path-escape", "uppercase", "space"])
def test_invalid_extension_names_are_rejected(name):
    with pytest.raises(ValueError):
        Extension(name=name, source="mail/index.ts")


def test_duplicate_names_are_rejected():
    with pytest.raises(click.ClickException):
        parse_manifest(
            '[skills]\ninclude=[]\n'
            '[[extensions]]\nname="mail"\nsource="mail/index.ts"\n'
            '[[extensions]]\nname="mail"\nsource="other/index.ts"\n',
            Path("bot.toml"),
        )


def test_library_packages_are_installed_but_their_own_extensions_are_not_loaded():
    manifest = parse_manifest(
        '[bot]\nrole="worker"\nenv_prefix="BOT"\n[skills]\ninclude=[]\n'
        '[packages]\npi=["npm:plain@1","npm:library@2"]\npi_library=["npm:library@2"]\n',
        Path("bot.toml"),
    )
    assert profile_settings(manifest)["packages"] == ["npm:plain@1", {"source": "npm:library@2", "extensions": []}]


def test_library_package_must_be_installed():
    with pytest.raises(click.ClickException):
        parse_manifest(
            '[skills]\ninclude=[]\n[packages]\npi=["npm:plain@1"]\npi_library=["npm:other@1"]\n',
            Path("bot.toml"),
        )


@pytest.mark.parametrize("role", ["cos", "manager", "worker"])
def test_generated_settings_use_only_manifest_and_role_defaults(role):
    manifest = parse_manifest(
        f'[bot]\nrole="{role}"\nenv_prefix="BOT"\n'
        '[skills]\ninclude=[]\n[packages]\npi=["npm:example@1"]\n',
        Path("bot.toml"),
    )
    settings = profile_settings(manifest, browser=role != "manager")
    assert settings["packages"] == manifest.packages.pi
    assert settings["battutaMemoryCapture"]["enabled"] == (role == "cos")
    assert ("pi-browser-use" in settings) == (role != "manager")
    assert not {"extensions", "defaultModel", "deviceId"} & settings.keys()


ROOT = Path(__file__).parents[4]


@pytest.mark.parametrize("profile", ["worker", "worker-influencer"])
def test_worker_profile_settings_carry_the_inactivity_limit(profile):
    manifest = load_profile(ROOT / f"bots/{profile}/bot.toml", "worker")
    assert profile_settings(manifest)["battutaClaudeInactivity"] == {"timeoutMs": 480_000}


def test_configured_inactivity_limit_reaches_profile_settings():
    text = (ROOT / "bots/worker/bot.toml").read_text().replace(
        "claude_inactivity_timeout_ms = 480000", "claude_inactivity_timeout_ms = 600000")
    assert "claude_inactivity_timeout_ms = 600000" in text
    assert profile_settings(parse_manifest(text, Path("bot.toml")))["battutaClaudeInactivity"] == {"timeoutMs": 600_000}


@pytest.mark.parametrize("profile,role", [("cos-bot", "cos"), ("manager-bot", "manager")])
def test_non_worker_profile_settings_have_no_inactivity_limit(profile, role):
    manifest = load_profile(ROOT / f"bots/{profile}/bot.toml", role)
    assert "battutaClaudeInactivity" not in profile_settings(manifest, browser=role == "cos")


def test_cos_manifest_selects_only_existing_non_cos_extensions():
    root = Path(__file__).parents[4]
    manifest = load_profile(root / "bots/cos-bot/bot.toml", "cos")
    assert "cos" not in {extension.name for extension in manifest.extensions}
    assert all((root / extension.source).is_file() for extension in manifest.extensions)


@pytest.mark.parametrize("source", ["../other.ts", "/tmp/other.ts", "missing.ts"], ids=["parent-escape", "absolute", "missing-file"])
def test_invalid_sources_do_not_create_extension_directory(tmp_path: Path, source: str):
    bot = tmp_path / "bots/manager-bot"
    with pytest.raises((click.ClickException, ValueError)):
        prepare_source_extensions(tmp_path, bot, [Extension(name="mail", source=source)])
    assert not (bot / ".pi/extensions").exists()
