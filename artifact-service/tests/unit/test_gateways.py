import pytest

from battuta_artifacts.gateways import check_visibility, load_gateways, resource_path
from battuta_artifacts.registry import ArtifactError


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
