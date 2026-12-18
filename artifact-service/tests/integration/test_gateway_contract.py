"""The gdrive gateway's method set must match across the Worker, catalog types and fake."""

import re
from pathlib import Path

import pytest

from battuta_artifacts.gateways import load_gateways, resource_path

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[3]
WORKER = REPO / "artifact-cf/gdrive-gateway/src/index.ts"
ASYNC_METHOD = re.compile(r"async (\w+)\(")
INTERFACE_METHOD = re.compile(r"^\s*(\w+)\(", re.MULTILINE)


def interface_methods(source: str) -> set[str]:
    body = re.search(r"interface GDriveGateway \{(.*?)\n\}", source, re.DOTALL).group(1)
    return set(INTERFACE_METHOD.findall(body))


def worker_methods(source: str) -> set[str]:
    return set(ASYNC_METHOD.findall(source)) - {"fetch"}


def test_method_sets_match_across_worker_types_and_fake():
    gateway = load_gateways()["gdrive"]
    types = resource_path(gateway.types).read_text()

    expected = worker_methods(WORKER.read_text())
    assert interface_methods(types) == expected
    assert worker_methods(resource_path(gateway.fake).read_text()) == expected
