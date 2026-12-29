"""Assemble disposable bot code; private state never enters this tree."""

import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tomllib

import click
from bot_setup.harness_skills import HARNESS_SKILLS
from bot_setup.skills import load_selection
from bot_setup.files import prepare_files
from bot_setup.manifest import BASE_NAME, load_profile
from bot_setup.extensions import profile_settings, source_extension_links

# The proxy service reads these from the installed root; private keys stay in ~/.battuta/.env.litellm.
LITELLM_FILES = ("litellm-proxy/config.yaml", "litellm-proxy/.env.example")
# The Caravan link reader runs from the installed root and reads its site map from config/ beside it.
# Its dependencies are installed by install-runtime; tests and node_modules never ship.
CARAVAN_FILES = ("battuta-caravan/package.json", "battuta-caravan/pnpm-lock.yaml", "battuta-caravan/.env.example", "config/battuta-caravan.yaml")
CARAVAN_SOURCE = "battuta-caravan/src"
CARAVAN_ENTRY = "battuta-caravan/src/main.ts"
CARAVAN_CONFIG = "config/battuta-caravan.yaml"
ARCHIVE_ROOTS = {"bots", "docs", ".agents", "memory-service", "litellm-proxy", "battuta-caravan", "RELEASE.md"}
INSTALLED_ROOTS = {"bots", "litellm-proxy", "battuta-caravan"}



def bot_profiles(root: Path) -> list[str]:
    """Every bot profile: each folder under bots/ that holds a bot.toml."""
    return sorted(path.parent.name for path in (root / "bots").glob("*/bot.toml"))


def role_of(profile: str) -> str:
    return "worker" if profile.startswith("worker-") else profile.removesuffix("-bot")


def write_profile_manifest(original: Path, bot: Path) -> None:
    """Copy a profile's bot.toml, with any shared base beside it so the bot stays relocatable."""
    text = (original / "bot.toml").read_text()
    extends = tomllib.loads(text).get("extends")
    if isinstance(extends, str):
        shutil.copy2(original / extends, bot / BASE_NAME)
        text = re.sub(r"(?m)^extends\s*=.*$", f'extends = "{BASE_NAME}"', text, count=1)
    (bot / "bot.toml").write_text(text)


def archive_member_allowed(member: tarfile.TarInfo) -> bool:
    parts = PurePosixPath(member.name).parts
    if not parts or ".." in parts or member.name.startswith("/") or not (member.isfile() or member.isdir()):
        return False
    # config/ is accepted only as a directory holding the Caravan site map, never as a general config folder.
    if member.name == "config":
        return member.isdir()
    if member.name == CARAVAN_CONFIG:
        return member.isfile()
    return parts[0] in ARCHIVE_ROOTS


def extract_bundle(archive: Path, destination: Path) -> None:
    if destination.is_symlink() or (destination.exists() and (not destination.is_dir() or any(destination.iterdir()))):
        raise click.ClickException("Extraction destination must be an empty regular directory")
    try:
        with tarfile.open(archive, "r:gz") as contents:
            members = contents.getmembers()
            if not all(archive_member_allowed(member) for member in members):
                raise click.ClickException("Archive contains an unsafe or unexpected member")
            destination.mkdir(parents=True, exist_ok=True)
            # The installed root keeps the bots, the proxy files and the Caravan reader its services read.
            installed = [member for member in members if PurePosixPath(member.name).parts[0] in INSTALLED_ROOTS or member.name in {"config", CARAVAN_CONFIG}]
            contents.extractall(destination, members=installed, filter="data")
    except (OSError, tarfile.TarError) as error:
        raise click.ClickException("Cannot extract bot archive; stop and inspect the verified input") from error
    validate_bundle(destination)


def compile_bots(source: Path, destination: Path) -> None:
    subprocess.run(["node", str(source / "scripts/packaging/build-bots.mjs"), str(source), str(destination)], check=True)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")


def release_manifest(manifest: dict) -> dict:
    for section in ("dependencies", "devDependencies", "optionalDependencies"):
        if section in manifest:
            manifest[section] = {
                name: version for name, version in manifest[section].items()
                if not version.startswith("workspace:")
            }
    return manifest


def stage_bots(source: Path, destination: Path, *, tag: str, tool_version: str, deployment: str = "main") -> None:
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) or not tool_version.startswith(tag[1:] + "+g"):
        raise click.ClickException("Release tag and Python tool version must match")
    if deployment not in ("main", "influencer"):
        raise click.ClickException("Release deployment must be main or influencer")
    if destination.is_symlink() or (destination.exists() and (not destination.is_dir() or any(destination.iterdir()))):
        raise click.ClickException("Release destination must be an empty regular directory")
    # Only the main bundle ships the Caravan link reader and its site map; the influencer bundle has none of these files.
    main = deployment == "main"
    caravan_files = CARAVAN_FILES if main else ()
    caravan_paths = (*caravan_files, CARAVAN_SOURCE) if main else ()
    profiles = bot_profiles(source)
    if not profiles:
        raise click.ClickException("No bot profiles: expected bots/<profile>/bot.toml")
    selections = {profile: load_selection(source / "bots" / profile / "bot.toml", source / "skills-hub") for profile in profiles}
    manifests = {profile: load_profile(source / "bots" / profile / "bot.toml", role_of(profile)) for profile in profiles}
    for profile, manifest in manifests.items():
        source_extension_links(source, destination / "bots" / profile, manifest.extensions)
        for extension in manifest.extensions:
            owner = source / Path(extension.source).parent
            for name in ("package.json", "pnpm-lock.yaml"):
                path = owner / name
                if path.is_symlink() or not path.is_file():
                    raise click.ClickException(f"Missing regular extension package file: {path}")
    harness_skills = {profile: manifest.harness.skills if manifest.harness else [] for profile, manifest in manifests.items()}
    for names in [*selections.values(), *harness_skills.values()]:
        for name in names:
            skill = source / "skills-hub" / name
            if not (skill / "SKILL.md").is_file():
                raise click.ClickException(f"Missing skill or invalid entry point: {skill / 'SKILL.md'}")
            if any(path.is_symlink() for path in [skill, *skill.rglob("*")]):
                raise click.ClickException(f"Skill resources must not be symlinks: {name}")
    for relative in ("docs", "RELEASE.md",
                     ".agents/skills/battuta-setup/references/development.md",
                     ".agents/skills/battuta-verify/references/checks.md", "memory-service/README.md",
                     *LITELLM_FILES, *caravan_paths):
        path = source / relative
        if any(item.is_symlink() for item in [path, *path.rglob("*")]):
            raise click.ClickException(f"Release files must not contain symlinks: {relative}")
    for relative in caravan_paths:
        if not (source / relative).exists():
            raise click.ClickException(f"Missing Caravan source: {relative}")
    for relative in ("RELEASE.md", ".agents/skills/battuta-setup/references/development.md",
                     ".agents/skills/battuta-verify/references/checks.md", "memory-service/README.md", *LITELLM_FILES, *caravan_files):
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / relative, target)
    if main:
        shutil.copytree(source / CARAVAN_SOURCE, destination / CARAVAN_SOURCE)
    shutil.copytree(source / "docs", destination / "docs", ignore=shutil.ignore_patterns("superpowers"))
    node_version = (source / ".node-version").read_text().strip()
    root_manifest = json.loads((source / "package.json").read_text())
    package_manager = root_manifest["packageManager"]
    overrides = root_manifest.get("pnpm", {}).get("overrides", {})
    packages = {profile: manifest.packages.pi.copy() for profile, manifest in manifests.items()}
    for profile in profiles:
        bot = destination / "bots" / profile
        (bot / ".pi/extensions").mkdir(parents=True)
        original = source / "bots" / profile
        runtime = source / "assignment-worker" if role_of(profile) == "worker" else original
        for name in ("package.json", "pnpm-lock.yaml"):
            shutil.copy2(runtime / name, bot / name)
        manifest = release_manifest(json.loads((bot / "package.json").read_text()))
        manifest["type"] = "module"
        write_json(bot / "package.json", manifest)
        write_profile_manifest(original, bot)
        prepare_files(source, bot, bot, [rule for rule in manifests[profile].files if rule.destination == "profile"], source_profile=original)
        for name in selections[profile]:
            shutil.copytree(source / "skills-hub" / name, bot / ".pi/skills" / name)
        (bot / ".pi/skills").mkdir(exist_ok=True)
        for name in harness_skills[profile]:
            shutil.copytree(source / "skills-hub" / name, bot / HARNESS_SKILLS / name)
        for extension in manifests[profile].extensions:
            entry = Path(extension.source)
            owner = source / entry.parent
            if entry.is_absolute() or ".." in entry.parts or not (source / entry).resolve().is_relative_to(source.resolve()) or not (source / entry).is_file():
                raise click.ClickException(f"Invalid extension source: {extension.source}")
            package = bot / ".pi/extensions" / extension.name
            package.mkdir()
            for name in ("package.json", "pnpm-lock.yaml"):
                shutil.copy2(owner / name, package / name)
            metadata = release_manifest(json.loads((package / "package.json").read_text()))
            if entry.parent.name == "memory-client" and overrides:
                metadata.setdefault("pnpm", {})["overrides"] = overrides
            metadata["type"] = "module"
            metadata["pi"] = {"extensions": ["dist/index.js"]}
            write_json(package / "package.json", metadata)
        write_json(bot / ".pi/extension-build.json", [entry.model_dump() for entry in manifests[profile].extensions])
        settings = profile_settings(manifests[profile])
        write_json(bot / ".pi/settings.json", settings)
        for rule in manifests[profile].files:
            if rule.destination != "private":
                continue
            for entry in rule.sources:
                path = original / entry.path
                if entry.root == "profile" and path.is_file():
                    (bot / entry.path).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, bot / entry.path)
    shutil.copy2(source / "LICENSE", destination / "bots/LICENSE")
    compile_bots(source, destination)
    for profile in profiles:
        (destination / "bots" / profile / ".pi/extension-build.json").unlink()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    write_json(destination / "bots/release.json", {"tag": tag, "commit": commit, "toolVersion": tool_version, "deployment": deployment, "node": node_version, "packageManager": package_manager, "skills": selections, "packages": packages})
    validate_bundle(destination)


def validate_bundle(root: Path) -> dict:
    try:
        metadata = json.loads((root / "bots/release.json").read_text())
        profiles = bot_profiles(root)
        if set(metadata["skills"]) != set(profiles):
            raise ValueError("profiles")
        if metadata["deployment"] == "main":
            for relative in (*CARAVAN_FILES, CARAVAN_ENTRY):
                path = root / relative
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"caravan: {relative}")
        elif metadata["deployment"] == "influencer":
            if (root / "battuta-caravan").exists() or (root / "config").exists():
                raise ValueError("caravan: influencer bundle must not carry Caravan files")
        else:
            raise ValueError("deployment")
        for profile in profiles:
            bot = root / "bots" / profile
            manifest = load_profile(bot / "bot.toml", role_of(profile))
            for extension in manifest.extensions:
                package = bot / ".pi/extensions" / extension.name
                # The worker extension starts its harness launcher and Claude and agy proxies from beside its bundle.
                outputs = (
                    ("dist/claude-proxy.js", "dist/agy-proxy.js", "dist/harness-launcher.js")
                    if extension.name == "assignment-worker"
                    else ()
                )
                for name in ("dist/index.js", *outputs, "package.json", "pnpm-lock.yaml"):
                    path = package / name
                    if path.is_symlink() or not path.is_file():
                        raise ValueError(f"extension: {path}")
            for rule in manifest.files:
                if rule.destination == "private" and not rule.optional:
                    for entry in rule.sources:
                        if entry.root == "profile" and not (bot / entry.path).is_file():
                            raise ValueError(f"template: {entry.path}")
            if not (bot / "AGENTS.md").is_file():
                raise ValueError(profile)
            for name in manifest.harness.skills if manifest.harness else []:
                if not (bot / HARNESS_SKILLS / name / "SKILL.md").is_file():
                    raise ValueError(f"harness skill: {name}")
            selected = bot / ".pi/skills"
            if {p.name for p in selected.iterdir()} != set(metadata["skills"][profile]):
                raise ValueError("skills")
            for name in metadata["skills"][profile]:
                if not (selected / name / "SKILL.md").is_file():
                    raise ValueError("skill entry")
        return metadata
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise click.ClickException(f"Invalid or incomplete bot bundle at {root}") from error
