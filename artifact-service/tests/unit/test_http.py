import os
import re
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from battuta_artifacts.app import create_app
from battuta_artifacts.registry import ArtifactError, Registry, SchemaError


def test_concurrent_replacement_never_combines_root_and_allowlist_revisions(http):
    # WAL lets the writer commit while the reader retains an older snapshot.
    with sqlite3.connect(http.db) as db:
        db.execute("PRAGMA journal_mode=WAL")
    (http.source / "private.js").write_text("never registered from this root")
    new_root = http.root / "new-source"
    new_root.mkdir()
    (new_root / "index.html").write_text("New entry")
    (new_root / "private.js").write_text("explicitly published from new root")
    find = Registry._find
    replace_once = [True]

    def replace_after_metadata(db, slug):
        item = find(db, slug)
        if replace_once[0]:
            replace_once[0] = False
            http.registry.replace_files("demo", source_root=str(new_root), entry_path="index.html", format="html",
                                        files={"index.html": "text/html", "private.js": "text/javascript"})
        return item

    client = http.client()
    # Interleave real registry replacement exactly between metadata and files.
    with patch.object(Registry, "_find", side_effect=replace_after_metadata):
        response = client.get("/artifacts/a/demo/private.js")
    assert response.status_code == 404
    assert client.get("/artifacts/a/demo/private.js").status_code == 404
    http.release()
    assert client.get("/artifacts/a/demo/private.js").text == "explicitly published from new root"


def test_edits_wait_for_release_and_deregistration_withdraws_the_artifact(http):
    client = http.client()
    response = client.get("/artifacts/a/demo", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"].endswith("/demo/")
    response = client.get("/artifacts/a/demo/")
    assert response.status_code == 200
    assert 'src="js/app.js"' in response.text
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    response = client.get("/artifacts/a/demo/js/app.js")
    assert response.status_code == 200
    assert "javascript" in response.headers["content-type"]
    (http.source / "js/app.js").write_text("changed source")
    assert client.get("/artifacts/a/demo/js/app.js").text == "console.log('live')"
    http.release()
    assert client.get("/artifacts/a/demo/js/app.js").text == "changed source"
    assert response.headers["cache-control"] == "no-store"
    http.registry.deregister("demo")
    assert client.get("/artifacts/a/demo/").status_code == 404
    assert (http.source / "index.html").exists()


@pytest.mark.parametrize(
    "path",
    ["secret.txt", "%2e%2e/secret.txt", "%252e%252e/secret.txt", "%2Fetc/passwd", "js//app.js",
     "js/%2e%2e/secret.txt", "index.html/", "js%5capp.js"],
    ids=["unlisted", "encoded-parent", "double-encoded-parent", "encoded-absolute", "empty-segment",
         "nested-encoded-parent", "trailing-slash", "encoded-backslash"],
)
def test_no_unlisted_or_traversal_or_absolute_path_access(http, path):
    response = http.client().get(f"/artifacts/a/demo/{path}")

    assert response.status_code == 404
    assert str(http.source) not in response.text


def assert_error_page(response, heading, *absent):
    assert response.status_code == 404
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-store"
    assert heading in response.text
    assert '<link rel="stylesheet" href="/artifacts/theme.css"' in response.text
    assert 'href="/artifacts/"' in response.text
    assert "<script" not in response.text
    for text in absent:
        assert text not in response.text


@pytest.mark.parametrize(
    "url",
    ["/artifacts/a/demo/nope.txt", "/artifacts/a/missing/", "/artifacts/a/demo/secret.txt", "/artifacts/111",
     "/elsewhere", "/artifacts/fonts/inter-latin.woff2"],
    ids=["unknown-file", "unknown-artifact", "unlisted-file", "unknown-route", "outside-artifacts", "unknown-font"],
)
def test_unknown_path_returns_styled_404_page(http, url):
    assert_error_page(http.client().get(url), "Nothing here to read", "nope", "private", str(http.source))


@pytest.mark.parametrize("path", [".env", "sub/.git/config", ".git/config", "sub/.hidden"],
                         ids=["dotfile", "nested-git", "git", "nested-dotfile"])
@pytest.mark.parametrize("slug", ["demo", "missing"], ids=["plain-artifact", "unknown-artifact"])
def test_hidden_request_paths_return_warning_page_without_bytes(http, slug, path):
    (http.source / ".env").write_text("SECRET-ENV")
    (http.source / "sub/.git").mkdir(parents=True)
    (http.source / "sub/.git/config").write_text("SECRET-GIT")

    assert_error_page(http.client().get(f"/artifacts/a/{slug}/{path}"), "Hidden files stay hidden", "SECRET", path)


def test_front_page_title_has_no_divider(http):
    client = http.client()
    assert "<hr" not in client.get("/artifacts/").text
    css = client.get("/artifacts/catalog.css")
    assert css.status_code == 200
    hero = re.search(r"^\.hero \{(.*?)\}", css.text, re.DOTALL | re.MULTILINE)
    assert hero is not None
    assert "border-block-end" not in hero.group(1)


def test_working_source_damage_never_reaches_the_served_snapshot(http):
    client = http.client()
    script = http.source / "js/app.js"
    script.unlink()
    assert client.get("/artifacts/a/demo/js/app.js").text == "console.log('live')"
    script.symlink_to(http.source / "secret.txt")
    assert client.get("/artifacts/a/demo/js/app.js").text == "console.log('live')"
    script.unlink()
    (http.source / "js").rmdir()
    outside = http.root / "outside"
    outside.mkdir()
    (outside / "app.js").write_text("secret")
    (http.source / "js").symlink_to(outside, target_is_directory=True)
    assert client.get("/artifacts/a/demo/js/app.js").text == "console.log('live')"


def test_hidden_files_cannot_be_registered(http):
    http.source.joinpath(".env").write_text("SECRET")
    with pytest.raises(ArtifactError):
        http.registry.register(slug="leaky", title="Leaky", description="Hidden", source_root=str(http.source),
                               entry_path="index.html", format="html",
                               files={"index.html": "text/html", ".env": "text/plain"})


def test_replaced_working_root_and_fifo_never_reach_the_served_snapshot(http):
    client = http.client()
    moved = http.root / "moved"
    http.source.rename(moved)
    http.source.symlink_to(moved, target_is_directory=True)
    assert client.get("/artifacts/a/demo/").status_code == 200
    http.source.unlink()
    moved.rename(http.source)
    script = http.source / "js/app.js"
    script.unlink()
    os.mkfifo(script)
    assert client.get("/artifacts/a/demo/js/app.js").text == "console.log('live')"


def test_startup_never_creates_or_upgrades_registry(http):
    missing = http.root / "missing.sqlite3"
    with pytest.raises(SchemaError, match="setup"):
        with TestClient(create_app(missing)):
            pass
    assert not missing.exists()
    before = http.db.read_bytes()
    with TestClient(create_app(http.db)) as client:
        assert client.get("/artifacts/a/demo/").status_code == 200
    assert http.db.read_bytes() == before


def test_published_html_is_served_byte_for_byte(http):
    page = b"<script src=\"https://tile.openstreetmap.org/x.js\"></script><p>plain page</p>"
    http.source.joinpath("index.html").write_bytes(page)
    http.release()
    response = http.client().get("/artifacts/a/demo/")
    assert response.status_code == 200
    assert response.content == page


def test_stored_but_unserved_version_file_returns_404(http):
    http.registry.add_version("demo", source_root=str(http.source), entry_path="index.html", format="html",
                              files={"index.html": "text/html", "js/app.js": "text/javascript"},
                              source_files={"secret.txt": "stored/secret.txt"}, status="published")
    client = http.client()

    assert client.get("/artifacts/a/demo/index.html").status_code == 200
    assert client.get("/artifacts/a/demo/stored/secret.txt").status_code == 404
    assert "stored/secret.txt" not in http.registry.get("demo")["serving"]["files"]
    assert (Path(http.registry.version("demo", 2)["root"]) / "stored/secret.txt").read_text() == "private"


ASSETS = Path(__file__).parents[2] / "src/battuta_artifacts/assets"
ICONS = {
    "favicon.ico": "image/vnd.microsoft.icon",
    "favicon.svg": "image/svg+xml",
    "apple-touch-icon.png": "image/png",
    "battuta-symbol.svg": "image/svg+xml",
    "battuta-artifacts-logo.svg": "image/svg+xml",
}


@pytest.mark.parametrize("name", list(ICONS), ids=list(ICONS))
def test_packaged_icon_is_served_byte_for_byte(http, name):
    response = http.client().get(f"/artifacts/{name}")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(ICONS[name])
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.content == (ASSETS / name).read_bytes()


def test_front_page_links_the_b_icon_and_shows_the_symbol_beside_the_title(http):
    html = http.client().get("/artifacts/").text

    assert '<link rel="icon" href="/artifacts/favicon.svg"' in html
    assert '<link rel="apple-touch-icon" href="/artifacts/apple-touch-icon.png"' in html
    assert re.search(r'<img[^>]*src="/artifacts/battuta-symbol\.svg"', html)
    assert "<h1>Artifacts</h1>" in html


def test_markdown_page_links_the_default_icon(http):
    (http.source / "report.md").write_text("# Report\n")
    http.registry.replace_files("demo", source_root=str(http.source), entry_path="report.md", format="markdown",
                                files={"report.md": "text/markdown"})
    http.release()

    html = http.client().get("/artifacts/a/demo/").text

    assert '<link rel="icon" href="/artifacts/favicon.svg"' in html
    assert '<link rel="apple-touch-icon" href="/artifacts/apple-touch-icon.png"' in html


def test_error_page_links_the_default_icon(http):
    html = http.client().get("/artifacts/a/missing/").text

    assert '<link rel="icon" href="/artifacts/favicon.svg"' in html
    assert '<link rel="apple-touch-icon" href="/artifacts/apple-touch-icon.png"' in html


def test_artifact_with_its_own_icon_is_served_unchanged(http):
    own = (b'<!doctype html><link rel="icon" href="own.ico"><link rel="apple-touch-icon" href="own.png">'
           b"<h1>Mine</h1>\n")
    (http.source / "custom.html").write_bytes(own)
    (http.source / "custom.ico").write_bytes(b"\x00\x00\x01\x00")
    http.registry.replace_files("demo", source_root=str(http.source), entry_path="custom.html", format="html",
                                files={"custom.html": "text/html", "custom.ico": "image/x-icon"})
    http.release()

    response = http.client().get("/artifacts/a/demo/")

    assert response.status_code == 200
    assert response.content == own
