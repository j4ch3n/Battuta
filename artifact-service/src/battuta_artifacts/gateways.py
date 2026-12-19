"""Catalog of shared gateway Workers that private apps may bind."""

import json
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .registry import ArtifactError

AUTHORING = Path(__file__).parent / "authoring"


class Gateway(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    service: str
    binding: str
    types: str
    fake: str
    export_name: str | None = None
    public_only: bool = False


@cache
def load_gateways() -> dict[str, Gateway]:
    try:
        entries = json.loads((AUTHORING / "gateways.json").read_text())
        return {name: Gateway.model_validate({"name": name, **entry}) for name, entry in entries.items()}
    except (OSError, ValueError) as exc:
        raise ArtifactError("Gateway catalog is unavailable.") from exc


def check_visibility(gateways: list[str] | tuple[str, ...], *, public: bool) -> None:
    """Refuse gateways that need a public app: a private app cannot sign users in."""
    catalog = load_gateways()
    for name in gateways:
        if catalog[name].public_only and not public:
            raise ArtifactError(f"--gateway {name} needs a public app; give the app --subdomain.")


def resource_path(relative: str) -> Path:
    return AUTHORING / relative
