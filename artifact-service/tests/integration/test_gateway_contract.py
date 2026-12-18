"""The gdrive gateway's method set must match across the Worker, catalog types, fake, and starter copy."""

import re
from pathlib import Path

import pytest

from battuta_artifacts.gateways import load_gateways, resource_path

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]
WORKER = REPO / "artifact-cf/gdrive-gateway/src/index.ts"
STARTER_TYPES = (Path(__file__).resolve().parents[2] / "src/battuta_artifacts/starters/private-app/api/src/gateways"
                 / "gdrive.d.ts")
ASYNC_METHOD = re.compile(r"async (\w+)\(")
INTERFACE_METHOD = re.compile(r"^\s*(\w+)\(", re.MULTILINE)


def interface_methods(source: str) -> set[str]:
    body = re.search(r"interface GDriveGateway \{(.*?)\n\}", source, re.DOTALL).group(1)
    return set(INTERFACE_METHOD.findall(body))


def worker_methods(source: str) -> set[str]:
    return set(ASYNC_METHOD.findall(source)) - {"fetch"}


def test_method_sets_match_across_worker_types_fake_and_starter():
    gateway = load_gateways()["gdrive"]
    types = resource_path(gateway.types).read_text()

    expected = worker_methods(WORKER.read_text())
    assert interface_methods(types) == expected
    assert worker_methods(resource_path(gateway.fake).read_text()) == expected
    assert interface_methods(STARTER_TYPES.read_text()) == expected


def test_starter_types_are_byte_identical_to_catalog_types():
    gateway = load_gateways()["gdrive"]

    assert STARTER_TYPES.read_bytes() == resource_path(gateway.types).read_bytes()
