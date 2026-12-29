import re

import pytest

from battuta_artifacts.bundles import _app_files

# A fresh init runs `pnpm run typecheck` before `vite build`, so the route tree must already list every file route.
ROUTE_CALL = re.compile(r'createFileRoute\(\s*"([^"]+)"\s*\)')


@pytest.mark.parametrize(
    ("gateways", "database"),
    [
        pytest.param((), False, id="storage"),
        pytest.param((), True, id="storage-database"),
        pytest.param(("auth",), False, id="storage-auth"),
        pytest.param(("auth",), True, id="storage-auth-database"),
    ],
)
def test_every_file_route_is_listed_in_the_route_tree(gateways, database):
    contents = _app_files("sizing", (), gateways, database, storage=True)
    tree = contents["src/routeTree.gen.ts"].decode()
    routes = {
        match.group(1)
        for path, source in contents.items()
        if path.startswith("src/routes/") and path.endswith((".ts", ".tsx"))
        for match in ROUTE_CALL.finditer(source.decode())
    }

    assert "/files/$" in routes
    missing = sorted(route for route in routes if f"'{route}': {{" not in tree)
    assert not missing, f"route tree is missing {missing}"
