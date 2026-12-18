import pytest

from battuta_artifacts.gateways import load_gateways, resource_path


@pytest.mark.parametrize("gateway", load_gateways().values(), ids=lambda gateway: gateway.name)
def test_catalog_entries_reference_existing_files(gateway):
    assert resource_path(gateway.types).is_file()
    assert resource_path(gateway.fake).is_file()
