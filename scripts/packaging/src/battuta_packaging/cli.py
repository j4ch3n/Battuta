"""Installed release packaging commands."""

from pathlib import Path
import os
import shutil

import click

from .bundle import stage_bots, validate_bundle, extract_bundle
from .runtime import install_runtime
from .launch import run_bot
from .notebooklm import check_login, check_port_free, find_executable
from .services import LITELLM_CONFIG, LITELLM_INSTALL_HINT, LITELLM_PORT, install_services
from bot_setup.env import read_env
from .wheel_metadata import build_herald_drills, build_wheels
from .instructions import BUNDLES, render_instructions


@click.group()
def main():
    """Assemble and validate Battuta release output."""


@main.command("build-wheels")
@click.option("--source", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path, resolve_path=True))
@click.option("--output", required=True, type=click.Path(file_okay=False, path_type=Path))
@click.option("--tag", required=True)
@click.option("--tool-version", required=True)
def wheels(source, output, tag, tool_version):
    """Build self-describing release wheels from checked-in runtime locks."""
    build_wheels(source, output, tag=tag, tool_version=tool_version)


@main.command("build-herald-drills")
@click.option("--source", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path, resolve_path=True))
@click.option("--output", required=True, type=click.Path(file_okay=False, path_type=Path))
def herald_drills(source, output):
    """Pack built-in Herald drills into standalone herald-drills.zip."""
    build_herald_drills(source, output)


@main.command("render-instructions")
@click.option("--source", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path, resolve_path=True))
@click.option("--platform", required=True, type=click.Choice(sorted(BUNDLES)))
@click.option("--tag", required=True)
@click.option("--tool-version", required=True)
@click.option("--archive", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--wheels-dir", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--output", required=True, type=click.Path(dir_okay=False, path_type=Path))
def instructions(source, platform, tag, tool_version, archive, wheels_dir, output):
    """Render the platform install instructions for a release."""
    output.write_text(render_instructions(source, platform, tag=tag, tool_version=tool_version, archive=archive, wheels_dir=wheels_dir))


@main.command("stage-bots")
@click.option("--source", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--destination", required=True, type=click.Path(file_okay=False, path_type=Path))
@click.option("--tag", required=True)
@click.option("--tool-version", required=True)
def stage(source, destination, tag, tool_version):
    """Build generated role profiles into an empty installation tree."""
    stage_bots(source.resolve(), destination, tag=tag, tool_version=tool_version)


@main.command("validate-bundle")
@click.option("--root", required=True, type=click.Path(file_okay=False, path_type=Path))
def validate_release(root):
    """Check installed role resources without a source catalog or Pi startup."""
    validate_bundle(root)


@main.command("extract-bots")
@click.option("--archive", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--root", required=True, type=click.Path(file_okay=False, path_type=Path))
def extract(archive, root):
    """Extract a checksum-verified archive into an empty destination."""
    extract_bundle(archive, root)


@main.command("install-runtime")
@click.option("--root", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path, resolve_path=True))
@click.option("--node", required=True, type=click.Path(dir_okay=False, path_type=Path))
def runtime(root, node):
    """Install locked JavaScript dependencies without starting bots."""
    install_runtime(root, node=node)


@main.command("install-studio-models")
def install_studio_models():
    """Download and verify release speech assets."""
    from .speech_models import install_models

    try:
        install_models(Path.home())
    except (OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error
    click.echo("Speech assets installed")


@main.command("verify-studio-models")
def verify_studio_models():
    """Verify provisioned speech assets."""
    from .speech_models import verify_models

    try:
        verify_models(Path.home())
    except (OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error
    click.echo("Speech assets verified")


@main.command("run-bot")
@click.option("--root", required=True, type=click.Path(exists=True, file_okay=False, path_type=Path, resolve_path=True))
@click.option("--bot", required=True)
@click.option("--env-file", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--node", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path, resolve_path=True))
@click.option("--mode", required=True, type=click.Choice(["service", "foreground-maintenance"]))
def launch(root, bot, env_file, node, mode):
    """Run exactly one named bot; stop its service before foreground maintenance."""
    run_bot(root, bot=bot, env_file=env_file, node=node, mode=mode)


@main.command("install-services")
@click.option("--root", required=True, type=click.Path(file_okay=False, path_type=Path))
@click.option("--env-file", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--node", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--replace", is_flag=True, help="Replace existing regular unit files with this release's definitions. Stop services first.")
@click.option("--deployment", type=click.Choice(["main", "influencer"]), default="main", show_default=True)
def services(root, env_file, node, replace, deployment):
    """Install user service units, never start or restart them."""
    install_services(root, env_file=env_file, node=node, replace=replace, deployment=deployment)


@main.command("notebooklm-check")
def notebooklm_check():
    """Check the NotebookLM port is free and the operator's login works. Reports only; never logs in or repairs."""
    executable = find_executable()
    check_port_free()
    check_login(executable)


@main.command("run-component")
@click.option("--component", required=True, type=click.Choice(["memory", "artifacts", "studio", "doc", "location", "herald", "colab", "litellm"]))
@click.option("--env-file", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
def component(component, env_file):
    """Run an installed application server with its private environment."""
    command = {"memory": "battuta-memory", "artifacts": "battuta-artifact", "studio": "battuta-studio", "doc": "battuta-doc",
               "location": "battuta-location", "herald": "battuta-herald", "colab": "battuta-colab", "litellm": "litellm"}[component]
    executable = shutil.which(command)
    if not executable:
        raise click.ClickException(LITELLM_INSTALL_HINT if component == "litellm" else f"Install {command} from the matching release wheel first")
    env = {**os.environ, **read_env(env_file)}
    env = {key: value for key, value in env.items() if "TELEGRAM" not in key}
    argv = [executable] if component in ("studio", "doc", "location", "colab") else [executable, "serve"]
    if component == "litellm":
        # Proxy only: no database, admin UI, or API docs.
        env |= {"DISABLE_ADMIN_UI": "True", "NO_DOCS": "True", "NO_OPENAPI": "True"}
        argv = [executable, "--config", str(LITELLM_CONFIG), "--host", "127.0.0.1", "--port", str(LITELLM_PORT)]
    os.umask(0o077)
    os.execve(executable, argv, env)


if __name__ == "__main__":
    main()
