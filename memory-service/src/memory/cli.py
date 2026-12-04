import json
from pathlib import Path

import click

from .config import MemoryConfig


@click.group()
def main():
    """Memory commands; service adds serve and model."""


@main.command()
@click.option("--json", "as_json", is_flag=True)
def doctor(as_json):
    from embedding.embedder import load_embedder
    from .server import open_memory_store
    config = MemoryConfig.from_env()
    try:
        store = open_memory_store(config, load_embedder(Path.home()))
    except (RuntimeError, ValueError, OSError) as error:
        raise click.ClickException(str(error)) from error
    result = {"ready": True, "store": str(store.root), "memories": len(store.records())}
    click.echo(json.dumps(result) if as_json else "Memory store ready")


@main.group()
def dream():
    """Run the memory dream."""


@dream.command("run")
def dream_run():
    """Worker entry: distill, consolidate and refresh overviews with the host's Claude Code."""
    from .dream import worker_main
    raise SystemExit(worker_main(MemoryConfig.from_env()))


if __name__ == "__main__":
    main()
