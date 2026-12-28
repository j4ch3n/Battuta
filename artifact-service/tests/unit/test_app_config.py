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
    storage_bucket_name,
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


@pytest.mark.parametrize("value", ["private", "public", ""])
def test_verify_output_refuses_visibility_binding_on_public_app(tmp_path, value):
    expected = EXPECTED["public"]()
    built = copy.deepcopy(expected)
    built["env"]["BATTUTA_APP_VISIBILITY"] = value
    _write_output(tmp_path, built)

    with pytest.raises(ArtifactError, match="BATTUTA_APP_VISIBILITY"):
        verify_output(tmp_path, expected)


def _private_storage_expected() -> dict:
    return render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                             private_host=PRIVATE_HOST, storage_bucket="bucket", private=True)


def test_verify_output_accepts_private_visibility_marker(tmp_path):
    expected = _private_storage_expected()
    _write_output(tmp_path, copy.deepcopy(expected))

    verify_output(tmp_path, expected)


@pytest.mark.parametrize("marker", [{"type": "text", "value": "public"}, {"type": "text", "value": ""}, None],
                         ids=["other-value", "empty-value", "missing"])
def test_verify_output_refuses_wrong_visibility_marker_on_private_app(tmp_path, marker):
    expected = _private_storage_expected()
    built = copy.deepcopy(expected)
    if marker is None:
        built["env"].pop("BATTUTA_APP_VISIBILITY")
    else:
        built["env"]["BATTUTA_APP_VISIBILITY"] = marker
    _write_output(tmp_path, built)

    with pytest.raises(ArtifactError, match="BATTUTA_APP_VISIBILITY"):
        verify_output(tmp_path, expected)


def test_verify_output_accepts_own_files_binding(tmp_path):
    expected = _private_storage_expected()
    assert expected["env"]["FILES"] == {"type": "r2", "name": "bucket"}
    _write_output(tmp_path, copy.deepcopy(expected))

    verify_output(tmp_path, expected)


def test_verify_output_refuses_other_apps_r2_bucket(tmp_path):
    expected = _private_storage_expected()
    built = copy.deepcopy(expected)
    built["env"]["OTHER_FILES"] = {"type": "r2", "name": storage_bucket_name("someone-else")}
    _write_output(tmp_path, built)

    with pytest.raises(ArtifactError, match="OTHER_FILES"):
        verify_output(tmp_path, expected)


def test_verify_output_refuses_second_r2_binding(tmp_path):
    expected = _private_storage_expected()
    built = copy.deepcopy(expected)
    built["env"]["FILES2"] = {"type": "r2", "name": expected["env"]["FILES"]["name"]}
    _write_output(tmp_path, built)

    with pytest.raises(ArtifactError, match="FILES2"):
        verify_output(tmp_path, expected)


def test_verify_output_refuses_r2_on_app_without_storage(tmp_path):
    expected = EXPECTED["public"]()
    built = copy.deepcopy(expected)
    built["env"]["FILES"] = {"type": "r2", "name": "x"}
    _write_output(tmp_path, built)

    with pytest.raises(ArtifactError, match="FILES"):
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


ARTIFACT_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


def test_storage_bucket_is_named_from_the_registry_id_not_the_slug():
    name = storage_bucket_name(ARTIFACT_ID)

    assert name == f"battuta-app-{ARTIFACT_ID}"
    assert len(name) == 48


@pytest.mark.parametrize("hosts", [{"private_host": PRIVATE_HOST}, {"public_host": PUBLIC_HOST}], ids=["private", "public"])
def test_deploy_binds_only_the_apps_own_bucket_as_files(hosts):
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               storage_bucket=storage_bucket_name(ARTIFACT_ID), **hosts)

    buckets = [entry for entry in config["env"].values() if entry["type"] == "r2"]
    assert config["env"]["FILES"] == buckets[0] == {"type": "r2", "name": f"battuta-app-{ARTIFACT_ID}"}
    assert len(buckets) == 1


def test_two_apps_bind_different_buckets_and_each_config_names_only_its_own():
    other_id = "9f8e7d6c-5b4a-4c3d-8e2f-1a0b9c8d7e6f"
    configs = {
        app_id: render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                                  private_host=PRIVATE_HOST, storage_bucket=storage_bucket_name(app_id))
        for app_id in (ARTIFACT_ID, other_id)
    }

    assert configs[ARTIFACT_ID]["env"]["FILES"] != configs[other_id]["env"]["FILES"]
    for app_id, other in ((ARTIFACT_ID, other_id), (other_id, ARTIFACT_ID)):
        text = json.dumps(configs[app_id])
        assert storage_bucket_name(app_id) in text and other not in text


def test_apps_without_storage_render_exactly_as_before():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               private_host=PRIVATE_HOST, has_database=True)

    assert "FILES" not in config["env"]


@pytest.mark.parametrize(
    ("hosts", "storage", "patterns"),
    [
        ({"private_host": PRIVATE_HOST}, True, ["_serverFn/*", "files", "files/*"]),
        ({"private_host": PRIVATE_HOST}, False, ["_serverFn/*"]),
        ({"public_host": PUBLIC_HOST}, True, None),
    ],
    ids=["private-storage", "private-no-storage", "public-storage"],
)
def test_file_route_is_routed_only_for_private_apps_with_storage(hosts, storage, patterns):
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               storage_bucket=storage_bucket_name(ARTIFACT_ID) if storage else None, **hosts)

    if patterns is None:
        assert "triggers" not in config
        assert config["domains"] == [PUBLIC_HOST]
    else:
        assert config["triggers"] == [{"type": "fetch", "pattern": f"{PRIVATE_HOST}/artifacts/a/{SLUG}/{p}"}
                                      for p in patterns]


def test_storage_bucket_is_refused_in_preview():
    with pytest.raises(ValueError):
        render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="preview",
                          storage_bucket=storage_bucket_name(ARTIFACT_ID))


def test_preview_binds_a_nameless_local_bucket_for_apps_with_storage():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="preview", has_storage=True)

    assert config["env"]["FILES"] == {"type": "r2"}


def test_deploy_with_storage_refuses_a_missing_bucket_name():
    with pytest.raises(ValueError):
        render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                          private_host=PRIVATE_HOST, has_storage=True)


def test_private_app_with_storage_gets_the_visibility_marker():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               private_host=PRIVATE_HOST, has_storage=True,
                               storage_bucket=storage_bucket_name(ARTIFACT_ID), private=True)

    assert config["env"]["BATTUTA_APP_VISIBILITY"] == {"type": "text", "value": "private"}


def test_public_app_with_storage_gets_no_visibility_marker():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="deploy",
                               public_host=PUBLIC_HOST, has_storage=True,
                               storage_bucket=storage_bucket_name(ARTIFACT_ID), private=False)

    assert "BATTUTA_APP_VISIBILITY" not in config["env"]
    assert "FILES" in config["env"]


@pytest.mark.parametrize("mode, host", [("deploy", {"private_host": PRIVATE_HOST}), ("preview", {})])
def test_private_app_without_storage_gets_no_visibility_marker(mode, host):
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode=mode, private=True, **host)

    assert "BATTUTA_APP_VISIBILITY" not in config["env"]


def test_preview_of_a_private_app_with_storage_gets_the_visibility_marker():
    config = render_app_config(slug=SLUG, worker_name=WORKER, bindings=BINDINGS, mode="preview", has_storage=True,
                               private=True)

    assert config["env"]["BATTUTA_APP_VISIBILITY"] == {"type": "text", "value": "private"}
