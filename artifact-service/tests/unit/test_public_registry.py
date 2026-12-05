from pathlib import Path

import pytest

from battuta_artifacts.registry import ArtifactError, Conflict, NotFound, Registry, migrate


@pytest.fixture
def registry(tmp_path):
    path = tmp_path / "registry.sqlite3"
    migrate(path)
    return Registry(path)


@pytest.fixture(autouse=True)
def no_project_checkout(monkeypatch):
    # Registrations with a project would otherwise resolve the sibling project registry.
    monkeypatch.setattr("battuta_artifacts.files.allowed_link_root", lambda project: None)


def write_html(tmp_path: Path, slug: str, text: str) -> str:
    source = tmp_path / slug
    source.mkdir(exist_ok=True)
    (source / "index.html").write_text(text)
    return str(source)


def register(registry, tmp_path, slug, text="<p>one</p>"):
    return registry.register(slug=slug, title=slug, description=slug, source_root=write_html(tmp_path, slug, text),
                             entry_path="index.html", format="html", files={"index.html": "text/html"}, status="published")


def add_version(registry, tmp_path, slug, text):
    return registry.add_version(slug, source_root=write_html(tmp_path, slug, text), entry_path="index.html", format="html",
                                files={"index.html": "text/html"}, status="published")


def test_set_public_and_private_bump_revision_only_on_change(registry, tmp_path):
    register(registry, tmp_path, "demo")

    public = registry.set_public("demo", public=True, subdomain="blog")
    assert (public["is_public"], public["subdomain"], public["revision"]) == (1, "blog", 2)
    assert registry.set_public("demo", public=True, subdomain="blog")["revision"] == 2

    private = registry.set_public("demo", public=False)
    assert (private["is_public"], private["subdomain"], private["revision"]) == (0, None, 3)


def test_refused_visibility_leaves_the_draft_unpublished(registry, tmp_path):
    register(registry, tmp_path, "live")
    registry.set_public("live", public=True, subdomain="blog")
    registry.register(slug="draft", title="draft", description="draft", source_root=write_html(tmp_path, "draft", "<p>d</p>"),
                      entry_path="index.html", format="html", files={"index.html": "text/html"}, status="draft")
    before = registry.get("draft")

    with pytest.raises(Conflict):
        registry.publish("draft", expected_revision=before["revision"], public=True, subdomain="blog")

    after = registry.get("draft")
    assert (after["status"], after["is_public"], after["revision"]) == ("draft", 0, before["revision"])


def test_publish_applies_private_in_the_same_commit(registry, tmp_path):
    register(registry, tmp_path, "demo")
    registry.set_public("demo", public=True, subdomain="blog")
    registry.add_version("demo", source_root=write_html(tmp_path, "demo", "<p>two</p>"), entry_path="index.html",
                         format="html", files={"index.html": "text/html"}, status="draft")

    item = registry.publish("demo", public=False)

    assert (item["status"], item["served_version"], item["is_public"], item["subdomain"]) == ("published", 2, 0, None)


def test_public_keeps_the_subdomain_unless_a_new_one_is_given(registry, tmp_path):
    register(registry, tmp_path, "demo")
    registry.set_public("demo", public=True, subdomain="blog")

    kept = registry.set_public("demo", public=True)

    assert (kept["subdomain"], kept["revision"]) == ("blog", 2)


@pytest.mark.parametrize("bad", ["", "-a", "a-", "A", "a.b", "x" * 64, "iamawesome"])
def test_rejects_invalid_or_reserved_subdomains(registry, tmp_path, bad):
    register(registry, tmp_path, "demo")

    with pytest.raises(ArtifactError):
        registry.set_public("demo", public=True, subdomain=bad)
    assert registry.get("demo")["is_public"] == 0


def test_subdomain_is_unique_across_artifacts(registry, tmp_path):
    register(registry, tmp_path, "one")
    register(registry, tmp_path, "two")
    registry.set_public("one", public=True, subdomain="blog")

    with pytest.raises(Conflict):
        registry.set_public("two", public=True, subdomain="blog")
    assert registry.get("two")["subdomain"] is None


def test_public_artifacts_skip_private_and_serve_the_rolled_back_version(registry, tmp_path):
    register(registry, tmp_path, "live")
    register(registry, tmp_path, "private")
    registry.set_public("live", public=True, subdomain="live")
    add_version(registry, tmp_path, "live", "<p>two</p>")
    registry.rollback("live", to=1)

    listed = registry.public_artifacts()

    assert [item["slug"] for item in listed] == ["live"]
    assert Path(listed[0]["serving"]["root"], "index.html").read_text() == "<p>one</p>"


def test_version_returns_the_requested_snapshot(registry, tmp_path):
    register(registry, tmp_path, "demo")
    add_version(registry, tmp_path, "demo", "<p>two</p>")

    first = registry.version("demo", 1)

    assert (first["entry_path"], first["format"], first["files"]) == ("index.html", "html", {"index.html": "text/html"})
    assert Path(first["root"], "index.html").read_text() == "<p>one</p>"
    assert Path(registry.version("demo", 2)["root"], "index.html").read_text() == "<p>two</p>"
    with pytest.raises(NotFound):
        registry.version("demo", 9)
