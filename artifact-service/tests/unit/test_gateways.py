import re

import pytest

from battuta_artifacts.gateways import check_visibility, load_gateways, resource_path
from battuta_artifacts.registry import ArtifactError


def _declares_named_export(source: str, name: str) -> bool:
    """True when the TypeScript source exports `name` directly or via `export { x as name }`."""
    direct = re.search(rf"export\s+(?:default\s+)?(?:abstract\s+)?(?:class|const|function)\s+{name}\b", source)
    renamed = re.search(rf"export\s*\{{[^}}]*\bas\s+{name}\b[^}}]*\}}", source)
    return bool(direct or renamed)


@pytest.mark.parametrize("gateway", [g for g in load_gateways().values() if g.export_name],
                         ids=lambda gateway: gateway.name)
def test_stand_in_declares_the_named_entrypoint_the_binding_asks_for(gateway):
    # A binding with exportName refuses to start the preview unless the stand-in has that named export.
    source = resource_path(gateway.fake).read_text(encoding="utf-8")

    assert _declares_named_export(source, gateway.export_name), (
        f"{gateway.fake} must export {gateway.export_name} to match gateways.json")


@pytest.mark.parametrize("gateway", load_gateways().values(), ids=lambda gateway: gateway.name)
def test_catalog_entries_reference_existing_files(gateway):
    assert resource_path(gateway.types).is_file()
    assert resource_path(gateway.fake).is_file()


@pytest.mark.parametrize(("gateways", "public", "refused"), [
    (["auth"], False, True),
    (["auth"], True, False),
    (["gdrive"], False, False),
    (["gdrive", "auth"], False, True),
], ids=["auth-private", "auth-public", "gdrive-private", "auth-with-gdrive-private"])
def test_public_only_gateways_refuse_private_apps(gateways, public, refused):
    if refused:
        with pytest.raises(ArtifactError):
            check_visibility(gateways, public=public)
    else:
        check_visibility(gateways, public=public)
