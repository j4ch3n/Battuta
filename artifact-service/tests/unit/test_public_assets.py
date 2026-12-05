import json
from html.parser import HTMLParser
from pathlib import Path

import pytest

from battuta_artifacts import public
from battuta_artifacts.public import beacon, build_assets, check_publishable, host_label, public_url
from battuta_artifacts.registry import ArtifactError

PAGE = "<html><body><p>hi</p></body></html>"


def make_version(root: Path, files: dict[str, str], *, format="html", entry="index.html") -> dict:
    root.mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return {"root": str(root), "entry_path": entry, "format": format,
            "files": {path: "text/html" for path in files}}


def make_item(slug: str, version: dict, subdomain: str | None = None) -> dict:
    return {"slug": slug, "subdomain": subdomain, "serving": version}


def beacon_src(html: str) -> str:
    class Finder(HTMLParser):
        value = None

        def handle_starttag(self, tag, attrs):
            if tag == "script" and dict(attrs).get("data-cf-beacon") is not None:
                self.value = dict(attrs)["data-cf-beacon"]

    finder = Finder()
    finder.feed(html)
    return finder.value


@pytest.mark.parametrize("version_files, entry, format", [
    ({"index.md": "# Notes"}, "index.md", "markdown"),
    ({"index.html": PAGE, "page.html": PAGE}, "page.html", "html"),
    ({"index.html": PAGE, "notes.md": "# Notes"}, "index.html", "html"),
    ({"index.html": PAGE, "notes.markdown": "# Notes"}, "index.html", "html"),
    ({"index.html": "<p>no body</p>"}, "index.html", "html"),
    ({"index.html": PAGE, "extra.htm": "<p>no body</p>"}, "index.html", "html"),
])
def test_check_publishable_refuses(tmp_path, version_files, entry, format):
    version = make_version(tmp_path / "v", version_files, format=format, entry=entry)
    with pytest.raises(ArtifactError):
        check_publishable(version)


def test_check_publishable_refuses_oversize_file(tmp_path):
    version = make_version(tmp_path / "v", {"index.html": PAGE})
    with open(tmp_path / "v" / "big.bin", "wb") as big:
        big.truncate(public.MAX_FILE_BYTES + 1)
    version["files"]["big.bin"] = "application/octet-stream"
    with pytest.raises(ArtifactError):
        check_publishable(version)


def test_check_publishable_accepts_html_artifact(tmp_path):
    version = make_version(tmp_path / "v", {"index.html": PAGE, "app.css": "body{}", "app.js": "1"})
    check_publishable(version)


@pytest.mark.parametrize("subdomain, expected", [
    ("blog", "blog/index.html"),
    (None, "iamawesome/demo/index.html"),
])
def test_asset_keys_use_host_label(tmp_path, subdomain, expected):
    version = make_version(tmp_path / "v", {"index.html": PAGE})
    assets = build_assets([make_item("demo", version, subdomain)], "token")
    assert list(assets) == [f"/{expected}"]


def test_beacon_only_in_html(tmp_path):
    version = make_version(tmp_path / "v", {"index.html": PAGE, "app.css": "body{}", "app.js": "1"})
    assets = build_assets([make_item("demo", version)], "token")
    html = assets["/iamawesome/demo/index.html"].decode()
    assert html.count("beacon.min.js") == 1
    assert b"beacon.min.js" not in assets["/iamawesome/demo/app.css"]
    assert b"beacon.min.js" not in assets["/iamawesome/demo/app.js"]


def test_beacon_is_spliced_before_body_end(tmp_path):
    version = make_version(tmp_path / "v", {"index.html": PAGE})
    html = build_assets([make_item("demo", version)], "token")["/iamawesome/demo/index.html"].decode()
    assert html.index("beacon.min.js") < html.index("</body>")
    assert html.startswith("<html><body><p>hi</p>")


def test_snapshot_files_unchanged_on_disk(tmp_path):
    version = make_version(tmp_path / "v", {"index.html": PAGE, "app.js": "1"})
    before = {name: (tmp_path / "v" / name).read_bytes() for name in ("index.html", "app.js")}
    build_assets([make_item("demo", version)], "token")
    after = {name: (tmp_path / "v" / name).read_bytes() for name in ("index.html", "app.js")}
    assert after == before


def test_token_is_escaped_and_round_trips(tmp_path):
    token = "'\"<"
    version = make_version(tmp_path / "v", {"index.html": PAGE})
    html = build_assets([make_item("demo", version)], token)["/iamawesome/demo/index.html"].decode()
    assert json.loads(beacon_src(html))["token"] == token


def test_beacon_helper_quotes_token():
    tag = beacon("abc")
    assert tag.startswith("<script defer")
    assert "beacon.min.js" in tag
    assert json.loads(beacon_src(tag))["token"] == "abc"


def test_html_without_body_end_fails_naming_slug(tmp_path):
    version = make_version(tmp_path / "v", {"index.html": "<p>no body</p>"})
    with pytest.raises(ArtifactError, match="demo"):
        build_assets([make_item("demo", version)], "token")


def test_total_file_count_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(public, "MAX_FILES", 1)
    version = make_version(tmp_path / "v", {"index.html": PAGE, "app.js": "1"})
    with pytest.raises(ArtifactError):
        build_assets([make_item("demo", version)], "token")


@pytest.mark.parametrize("subdomain, slug, expected", [
    ("blog", "demo", "https://blog.example.com/"),
    (None, "demo", "https://iamawesome.example.com/demo/"),
])
def test_public_url(subdomain, slug, expected):
    assert public_url(make_item(slug, {}, subdomain), "example.com") == expected


def test_host_label_for_shared_artifact():
    assert host_label(make_item("demo", {}, None)) == "iamawesome/demo"
    assert host_label(make_item("demo", {}, "blog")) == "blog"
