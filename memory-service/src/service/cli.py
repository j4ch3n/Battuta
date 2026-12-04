import json
from dataclasses import replace
from pathlib import Path

import click

from memory import cli as memory_cli
from memory.config import MemoryConfig


@click.group()
def main():
    """Local memory service: memory and snippet MCP servers on one embedding model."""


@main.command()
@click.option("--host", default=None)
@click.option("--port", type=int, default=None)
def serve(host, port):
    import uvicorn
    from embedding.embedder import load_embedder
    from .app import create_app
    config = MemoryConfig.from_env()
    config = replace(config, host=host or config.host, port=port or config.port)
    uvicorn.run(create_app(config, lambda: load_embedder(Path.home())), host=config.host, port=config.port)


@main.group()
def model():
    """Provision and verify the local embedding model."""


@model.command("install")
@click.option("--from-dir", "source_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
def model_install(source_dir):
    from embedding.model_setup import install_model
    try:
        manifest = install_model(Path.home(), source_dir)
    except (RuntimeError, OSError) as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(manifest))


@model.command("verify")
@click.option("--json", "as_json", is_flag=True)
def model_verify(as_json):
    from embedding.model_setup import verify_model
    try:
        manifest = verify_model(Path.home())
    except RuntimeError as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(manifest) if as_json else "Local model verified")


for name, command in memory_cli.main.commands.items():
    main.add_command(command, name)
