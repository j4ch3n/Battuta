import copy
import json

import pytest

from battuta_artifacts.deploy import (
    ASSETS_DIR,
    STATIC_BUDGET_BYTES,
    WORKER_CONFIG,
    Binding,
    base_path,
    gateway_bindings,
    render_app_config,
    size_warning,
    static_size,
    verify_output,
    write_app_config,
)
from battuta_artifacts.gateways import load_gateways
from battuta_artifacts.registry import ArtifactError

SLUG = "notes"
WORKER = "battuta-app-notes"
BINDINGS = [Binding(binding="GDRIVE", service="battuta-gateway-gdrive")]
PRIVATE_HOST = "artifacts.example.com"
PUBLIC_HOST = "notes.example.org"


def _expected(mode: str, *, private_host=None, public_host=None) -> dict:
    return render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode=mode,
                             private_host=private_host, public_host=public_host)


EXPECTED = {
    "private": lambda: _expected("deploy", private_host=PRIVATE_HOST),
    "public": lambda: _expected("deploy", public_host=PUBLIC_HOST),
}


def _write_output(root, config: dict, *, assets=None) -> None:
    path = root / WORKER_CONFIG
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config), encoding="utf-8")
    for name, data in (assets or {"index.html": b"<html></html>", "assets/app.js": b"x" * 10}).items():
        target = root / ASSETS_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


@pytest.mark.parametrize(
    ("kwargs", "app_id", "routing"),
    [
        ({"mode": "preview"}, f"{SLUG}-dev", {}),
        ({"mode": "deploy", "private_host": PRIVATE_HOST}, SLUG,
         {"triggers": [{"type": "fetch", "pattern": f"{PRIVATE_HOST}/artifacts/a/{SLUG}/_serverFn/*"}]}),
        ({"mode": "deploy", "public_host": PUBLIC_HOST}, SLUG, {"domains": [PUBLIC_HOST]}),
    ],
    ids=["preview", "private-deploy", "public-deploy"],
)
def test_render_app_config_modes(kwargs, app_id, routing):
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, **kwargs)

    assert config["name"] == WORKER
    assert config["workersDev"] is False
    assert config["previewUrls"] is False
    assert config["env"] == {"GDRIVE": {"type": "worker", "worker": "battuta-gateway-gdrive",
                                        "props": {"appId": app_id}}}
    assert {k: config[k] for k in ("triggers", "domains") if k in config} == routing


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "preview", "private_host": PRIVATE_HOST},
        {"mode": "preview", "public_host": PUBLIC_HOST},
        {"mode": "deploy"},
        {"mode": "deploy", "private_host": PRIVATE_HOST, "public_host": PUBLIC_HOST},
        {"mode": "staging", "public_host": PUBLIC_HOST},
    ],
    ids=["preview-private-host", "preview-public-host", "deploy-no-host", "deploy-both-hosts", "unknown-mode"],
)
def test_render_app_config_rejects_invalid_combinations(kwargs):
    with pytest.raises(ValueError):
        render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, **kwargs)


@pytest.mark.parametrize(("public", "expected"), [(True, "/"), (False, f"/artifacts/a/{SLUG}/")],
                         ids=["public", "private"])
def test_base_path(public, expected):
    assert base_path(SLUG, public) == expected


def test_auth_binding_carries_entrypoint_and_role_props_with_the_public_origin():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=gateway_bindings(["auth"]), mode="deploy",
                               public_host=PUBLIC_HOST)

    assert config["env"] == {"AUTH": {
        "type": "worker", "worker": "auth-gateway", "exportName": "AuthGateway",
        "props": {"role": "app", "appId": SLUG, "origin": f"https://{PUBLIC_HOST}",
                  "providers": ["google", "email-code"]},
    }}


def test_auth_preview_binding_omits_the_origin():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=gateway_bindings(["auth"]), mode="preview")

    assert config["env"]["AUTH"]["props"] == {"role": "app", "appId": f"{SLUG}-dev",
                                              "providers": ["google", "email-code"]}


def test_auth_binding_refuses_a_private_host():
    with pytest.raises(ValueError):
        render_app_config(slug=SLUG, worker_name=WORKER, bindings=gateway_bindings(["auth"]), mode="deploy",
                          private_host=PRIVATE_HOST)


def test_gdrive_binding_keeps_app_id_props_without_entrypoint():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=gateway_bindings(["gdrive"]), mode="deploy",
                               public_host=PUBLIC_HOST)

    assert config["env"] == {"GDRIVE": {"type": "worker", "worker": load_gateways()["gdrive"].service,
                                        "props": {"appId": SLUG}}}


def test_write_app_config_writes_json_under_battuta_dir(tmp_path):
    config = _expected("preview")

    path = write_app_config(tmp_path, config)

    assert path == tmp_path / ".battuta" / "cloudflare.json"
    assert json.loads(path.read_text(encoding="utf-8")) == config


@pytest.mark.parametrize("kind", ["private", "public"])
def test_verify_output_accepts_matching_build(tmp_path, kind):
    expected = EXPECTED[kind]()
    _write_output(tmp_path, copy.deepcopy(expected))

    verify_output(tmp_path, expected)


@pytest.mark.parametrize(
    ("kind", "mutate"),
    [
        ("private", lambda c: c.update(name="someone-else")),
        ("private", lambda c: c.update(workersDev=True)),
        ("private", lambda c: c.update(previewUrls=True)),
        ("private", lambda c: c["triggers"].append({"type": "fetch", "pattern": "other.example.com/*"})),
        ("public", lambda c: c.pop("domains")),
        ("private", lambda c: c["env"]["GDRIVE"]["props"].update(appId="other-app")),
        ("private", lambda c: c["env"].pop("GDRIVE")),
    ],
    ids=["name", "workers-dev", "preview-urls", "extra-trigger", "missing-domain",
         "gateway-app-id", "gateway-binding-missing"],
)
def test_verify_output_rejects_drift(tmp_path, kind, mutate):
    expected = EXPECTED[kind]()
    built = copy.deepcopy(expected)
    mutate(built)
    _write_output(tmp_path, built)

    with pytest.raises(ArtifactError):
        verify_output(tmp_path, expected)


def test_verify_output_allows_extra_author_binding(tmp_path):
    expected = EXPECTED["private"]()
    built = copy.deepcopy(expected)
    built["env"]["AUTHOR_KV"] = {"type": "kv_namespace", "id": "abc"}
    _write_output(tmp_path, built)

    verify_output(tmp_path, expected)


def test_verify_output_requires_worker_config(tmp_path):
    with pytest.raises(ArtifactError):
        verify_output(tmp_path, EXPECTED["private"]())


def test_static_size_counts_only_assets(tmp_path):
    _write_output(tmp_path, {}, assets={"a.js": b"123", "sub/b.css": b"12345"})
    (tmp_path / "v1" / "outside.bin").write_bytes(b"x" * 100)

    assert static_size(tmp_path) == 8


@pytest.mark.parametrize(
    ("size", "warns"),
    [(STATIC_BUDGET_BYTES - 1, False), (STATIC_BUDGET_BYTES, False), (STATIC_BUDGET_BYTES + 1, True)],
    ids=["below", "at-budget", "above"],
)
def test_size_warning_threshold(size, warns):
    assert (size_warning(size) is not None) is warns


def test_static_size_over_budget_warns(tmp_path):
    big = tmp_path / ASSETS_DIR / "big.bin"
    big.parent.mkdir(parents=True)
    with big.open("wb") as handle:
        handle.truncate(STATIC_BUDGET_BYTES + 1)

    assert size_warning(static_size(tmp_path)) is not None


def test_preview_database_binding_is_local_d1():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="preview", has_database=True)

    assert config["env"]["DB"] == {"type": "d1"}


def test_deploy_database_binding_carries_the_database_id():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               public_host=PUBLIC_HOST, has_database=True, database_id="db-1")

    assert config["env"]["DB"] == {"type": "d1", "id": "db-1"}
    assert config["env"]["GDRIVE"]["props"] == {"appId": SLUG}


def test_deploy_build_without_an_id_leaves_the_database_for_the_deploy():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               private_host=PRIVATE_HOST, has_database=True)

    assert "DB" not in config["env"]


def test_apps_without_a_database_have_no_database_binding():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="preview")

    assert "DB" not in config["env"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"mode": "preview", "has_database": True, "database_id": "db-1"},
        {"mode": "deploy", "public_host": PUBLIC_HOST, "database_id": "db-1"},
    ],
    ids=["preview-with-id", "id-without-database"],
)
def test_database_id_is_refused_where_it_does_not_apply(kwargs):
    with pytest.raises(ValueError):
        render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, **kwargs)
