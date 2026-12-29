import re

from battuta_artifacts.deploy import Binding, render_app_config, storage_bucket_name

SLUG = "notes"
WORKER = "battuta-app-notes"
PRIVATE_HOST = "private.example.test"
ARTIFACT_ID = "0123456789abcdef0123456789abcdef"


def _matches(pattern: str, path: str) -> bool:
    # Route patterns: `*` matches any characters (including `?` and `/`); everything else is literal.
    regex = ".*".join(re.escape(part) for part in pattern.split("*"))
    return re.fullmatch(regex, path) is not None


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
