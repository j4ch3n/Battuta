import re
from pathlib import Path

from battuta_artifacts.deploy import Binding, render_app_config, storage_bucket_name

SLUG = "notes"
WORKER = "battuta-app-notes"
PRIVATE_HOST = "private.example.test"
ARTIFACT_ID = "0123456789abcdef0123456789abcdef"

REPO_ROOT = Path(__file__).resolve().parents[3]
ARTIFACT_SERVICE = Path(__file__).resolve().parents[2]
FILES_TS = ARTIFACT_SERVICE / "src/battuta_artifacts/starters/storage/src/server/files.ts"
ARTIFACT_DOC = REPO_ROOT / "docs/artifact-service.md"
SKILL_FILE_STORAGE = REPO_ROOT / "skills-hub/artifacts/references/file-storage.md"


def _matches(pattern: str, path: str) -> bool:
    # Route patterns: `*` matches any characters (including `?` and `/`); everything else is literal.
    regex = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(regex, path) is not None


def test_list_is_documented_at_files_slash():
    # The starter has no client that calls the list, so this checks the documented contract, not a live request.
    header = "\n".join(FILES_TS.read_text().splitlines()[:5])
    assert "GET /files/" in header
    assert "GET /files lists" not in header

    doc = ARTIFACT_DOC.read_text()
    assert "The file list is `<private host>/artifacts/a/<slug>/files/`" in doc

    skill_ref = SKILL_FILE_STORAGE.read_text()
    assert "- `GET files/`: list files" in skill_ref
    assert "- `GET files`: list files" not in skill_ref


def test_private_patterns_route_list_with_query_and_not_files2():
    config = render_app_config(
        slug=SLUG, worker_name=WORKER, bindings=[], mode="deploy",
        private_host=PRIVATE_HOST, has_storage=True,
        storage_bucket=storage_bucket_name(ARTIFACT_ID), private=True,
    )
    patterns = [t["pattern"] for t in config["triggers"]]
    base = f"{PRIVATE_HOST}/artifacts/a/{SLUG}"
    assert f"{base}/files/*" in patterns

    for path in ["files/", "files/?prefix=a", "files/?limit=1&cursor=x", "files/a.txt"]:
        assert any(_matches(p, f"{base}/{path}") for p in patterns), path

    for path in ["files2", "files2?x=1", "files2/"]:
        assert not any(_matches(p, f"{base}/{path}") for p in patterns), path
