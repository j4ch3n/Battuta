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
    from embedding.reranker import load_reranker
    from .app import create_app
    config = MemoryConfig.from_env()
    config = replace(config, host=host or config.host, port=port or config.port)
    app = create_app(config, lambda: load_embedder(Path.home()), load_reranker=lambda: load_reranker(Path.home()))
    uvicorn.run(app, host=config.host, port=config.port)


@main.group()
def model():
    """Provision and verify the local embedding model."""


@model.command("install")
@click.option("--from-dir", "source_dir", type=click.Path(exists=True, file_okay=False, path_type=Path),
              help="Offline embedding model files.")
@click.option("--reranker-from-dir", "reranker_dir", type=click.Path(exists=True, file_okay=False, path_type=Path),
              help="Offline reranking model files.")
def model_install(source_dir, reranker_dir):
    """Provision the embedding and reranking models, downloading any not supplied offline."""
    from embedding.model_setup import embedder_spec, install_model, reranker_spec
    try:
        manifests = {
            "embedding": install_model(Path.home(), source_dir, embedder_spec()),
            "reranking": install_model(Path.home(), reranker_dir, reranker_spec()),
        }
    except (RuntimeError, OSError) as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(manifests))


@model.command("verify")
@click.option("--json", "as_json", is_flag=True)
def model_verify(as_json):
    from embedding.model_setup import embedder_spec, reranker_spec, verify_model
    try:
        manifests = {"embedding": verify_model(Path.home(), embedder_spec()), "reranking": verify_model(Path.home(), reranker_spec())}
    except RuntimeError as error:
        raise click.ClickException(str(error)) from error
    click.echo(json.dumps(manifests) if as_json else "Local models verified")


for name, command in memory_cli.main.commands.items():
    main.add_command(command, name)
