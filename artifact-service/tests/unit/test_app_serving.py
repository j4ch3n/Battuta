"""Private app files are served from the served version's build site; public apps have no local files."""

import pytest
from fastapi.testclient import TestClient

from battuta_artifacts.app import app_site_file, create_app


@pytest.fixture
def served_app(app):
    assert app.build().exit_code == 0
    app.store.publish("sizing")
    return app


@pytest.mark.parametrize("path", ["", "assets/app.js", "index.html"], ids=["root", "asset", "shell-file"])
def test_private_app_serves_build_site_files(served_app, path):
    response = served_app.get(path)
    assert response.status_code == 200


def test_private_app_root_and_extensionless_deep_link_return_the_shell(served_app):
    shell = served_app.get("").text
    assert "<div id=root></div>" in shell
    assert served_app.get("checklist/today").text == shell
    assert served_app.get("checklist/").text == shell


@pytest.mark.parametrize("path", ["assets/missing.js", "missing.css"], ids=["missing-asset", "missing-style"])
def test_private_app_missing_file_with_an_extension_is_not_found(served_app, path):
    response = served_app.get(path)
    assert response.status_code == 404
    assert "Nothing here to read" in response.text


@pytest.mark.parametrize("path", [".env", "assets/.hidden", ".battuta/cloudflare.json"])
def test_private_app_refuses_hidden_paths(served_app, path):
    response = served_app.get(path)
    assert response.status_code == 404
    assert "Hidden files stay hidden" in response.text


@pytest.mark.parametrize("app", [True], indirect=True)
@pytest.mark.parametrize("path", ["", "index.html", "assets/app.js", "checklist"], ids=["root", "shell", "asset", "deep-link"])
def test_public_app_serves_nothing_locally(app, path):
    assert app.build().exit_code == 0
    app.store.publish("sizing")

    assert app.get(path).status_code == 404


@pytest.mark.parametrize(("files", "path", "expected"), [
    ({"_build/site/index.html": "text/html"}, "", "_build/site/index.html"),
    ({"_build/site/index.html": "text/html"}, "nested/route", "_build/site/index.html"),
    ({"_build/site/index.html": "text/html", "_build/site/a.js": "text/javascript"}, "a.js", "_build/site/a.js"),
    ({"_build/site/index.html": "text/html"}, "a.js", None),
    ({}, "", None),
], ids=["root", "deep-link", "exact-file", "missing-file", "no-site"])
def test_app_site_file_selects_exact_files_then_the_shell(files, path, expected):
    assert app_site_file(files, path) == expected


@pytest.mark.parametrize("app", [True], indirect=True)
def test_catalog_links_a_public_app_to_its_public_url_only(app):
    assert app.build().exit_code == 0
    app.store.publish("sizing")
    with TestClient(create_app(app.store.path)) as client:
        rows = client.get("/artifacts/catalog").json()["artifacts"]
        index = client.get("/artifacts/").text

    assert [(row["slug"], row["url"]) for row in rows] == [("sizing", "https://blog.example.test/")]
    assert 'href="https://blog.example.test/"' in index
    assert "/artifacts/a/sizing/" not in index


def test_catalog_keeps_a_private_app_on_the_local_service(served_app):
    with TestClient(create_app(served_app.store.path)) as client:
        rows = client.get("/artifacts/catalog").json()["artifacts"]

    assert [row["url"] for row in rows] == ["/artifacts/a/sizing/"]
