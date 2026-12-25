"""deploy-worker.sh runs the optional hook, syncs required secrets, then deploys, using a stubbed pnpm."""

import json
import os
import re
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts/cloudflare/deploy-worker.sh"
AUTH_GATEWAY_CONFIG = ROOT / "artifact-cf/auth-gateway/wrangler.jsonc"
SECRETS = {"WORKER_ALPHA": "alpha-value-123", "WORKER_BETA": "beta-value-456"}

WRANGLER_JSONC = """{
  // Comments and trailing commas are allowed in the config.
  "name": "worker-under-test",
  "secrets": {
    "required": ["WORKER_ALPHA", "WORKER_BETA",],
  },
}
"""

PNPM_STUB = """#!/usr/bin/env bash
set -euo pipefail
if [[ "$1 $2 $3" == "exec wrangler secret" ]]; then
  printf 'secret-put %s %s\\n' "$5" "$(cat)" >> "$STUB_LOG"
elif [[ "$1 $2 $3" == "exec wrangler deploy" ]]; then
  printf 'pnpm exec wrangler deploy\\n' >> "$STUB_LOG"
  cp "$5" "$STUB_LOG.deployed-config"
else
  printf 'pnpm %s\\n' "$*" >> "$STUB_LOG"
fi
"""

PREDEPLOY = """#!/usr/bin/env bash
set -euo pipefail
pnpm exec wrangler d1 migrations apply AUTH_DB --remote
"""

MARKED_JSONC = """{
  "name": "worker-under-test",
  "d1_databases": [{ "binding": "DB", "database_id": "${WORKER_DB_ID}" }],
  "vars": { "ORIGIN": "https://auth.${PUBLIC_DOMAIN}" },
  "secrets": { "required": ["WORKER_ALPHA"] },
}
"""


EMAIL_SENDER_JSONC = """{
  "name": "worker-under-test",
  "vars": { "AUTH_EMAIL_FROM": "${AUTH_EMAIL_FROM}" },
  "secrets": { "required": ["RESEND_API_KEY", "WORKER_ALPHA"] },
}
"""

EMAIL_SENDER_VALUES = {
    "RESEND_API_KEY": "re-value-789",
    "WORKER_ALPHA": "alpha-value-123",
    "AUTH_EMAIL_FROM": "sign-in@example.com",
}


@pytest.fixture
def workspace(tmp_path):
    package = tmp_path / "worker"
    (package / "scripts").mkdir(parents=True)
    (package / "wrangler.jsonc").write_text(WRANGLER_JSONC)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "pnpm").write_text(PNPM_STUB)
    (bin_dir / "pnpm").chmod(0o755)
    return package, bin_dir, tmp_path / "stub.log"


def run_deploy(package, bin_dir, log, env_overrides):
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": str(log)}
    env.update(env_overrides)
    return subprocess.run(
        ["bash", str(SCRIPT), str(package)], env=env, capture_output=True, text=True, cwd=package.parent
    )


@pytest.mark.parametrize("with_predeploy", [True, False])
def test_deploy_runs_predeploy_then_puts_secrets_then_deploys_in_order(workspace, with_predeploy):
    package, bin_dir, log = workspace
    if with_predeploy:
        (package / "scripts/predeploy.sh").write_text(PREDEPLOY)

    result = run_deploy(package, bin_dir, log, SECRETS)

    assert result.returncode == 0, result.stderr
    expected = ["pnpm exec wrangler d1 migrations apply AUTH_DB --remote"] if with_predeploy else []
    expected += [f"secret-put {name} {value}" for name, value in SECRETS.items()]
    expected.append("pnpm exec wrangler deploy")
    assert log.read_text().splitlines() == expected


def test_missing_secret_fails_before_any_call_and_never_echoes_values(workspace):
    package, bin_dir, log = workspace
    result = run_deploy(package, bin_dir, log, {"WORKER_ALPHA": SECRETS["WORKER_ALPHA"]})

    assert result.returncode != 0
    assert "WORKER_BETA" in result.stderr
    assert not log.exists()
    for value in SECRETS.values():
        assert value not in result.stdout + result.stderr


def test_secret_values_are_not_echoed_on_success(workspace):
    package, bin_dir, log = workspace
    result = run_deploy(package, bin_dir, log, SECRETS)

    assert result.returncode == 0, result.stderr
    for value in SECRETS.values():
        assert value not in result.stdout + result.stderr


def test_failing_predeploy_stops_before_any_secret_is_written(workspace):
    package, bin_dir, log = workspace
    (package / "scripts/predeploy.sh").write_text("#!/usr/bin/env bash\nexit 3\n")

    result = run_deploy(package, bin_dir, log, SECRETS)

    assert result.returncode != 0
    assert not log.exists()


def test_markers_are_filled_from_the_environment_and_the_filled_config_is_removed(workspace):
    package, bin_dir, log = workspace
    (package / "wrangler.jsonc").write_text(MARKED_JSONC)

    result = run_deploy(package, bin_dir, log, {
        "WORKER_ALPHA": "alpha-value-123", "WORKER_DB_ID": "db-123",
        "BATTUTA_PUBLIC_ARTIFACT_BASE_URL": "https://apps.example.org",
    })

    assert result.returncode == 0, result.stderr
    deployed = Path(f"{log}.deployed-config").read_text()
    assert '"database_id": "db-123"' in deployed
    assert '"ORIGIN": "https://auth.apps.example.org"' in deployed
    assert "${" not in deployed
    assert not (package / "wrangler.deploy.jsonc").exists()
    assert "${WORKER_DB_ID}" in (package / "wrangler.jsonc").read_text()


@pytest.mark.parametrize("missing", ["WORKER_DB_ID", "BATTUTA_PUBLIC_ARTIFACT_BASE_URL"])
def test_a_missing_marker_value_fails_before_any_call(workspace, missing):
    package, bin_dir, log = workspace
    (package / "wrangler.jsonc").write_text(MARKED_JSONC)
    env = {"WORKER_ALPHA": "alpha-value-123", "WORKER_DB_ID": "db-123",
           "BATTUTA_PUBLIC_ARTIFACT_BASE_URL": "https://apps.example.org"}
    del env[missing]

    result = run_deploy(package, bin_dir, log, env)

    assert result.returncode != 0
    assert not log.exists()
    assert not (package / "wrangler.deploy.jsonc").exists()
    assert "alpha-value-123" not in result.stdout + result.stderr



def load_jsonc(path):
    text = path.read_text()
    return json.loads(
        re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*[\s\S]*?\*/|,(?=\s*[}\]])', lambda m: m.group(1) or "", text)
    )


@pytest.mark.parametrize("setting", ["RESEND_API_KEY", "AUTH_EMAIL_FROM"])
@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_unset_email_sender_setting_fails_before_any_call_and_names_it(workspace, setting, value):
    package, bin_dir, log = workspace
    (package / "wrangler.jsonc").write_text(EMAIL_SENDER_JSONC)
    env = {**EMAIL_SENDER_VALUES}
    if value is None:
        del env[setting]
    else:
        env[setting] = value

    result = run_deploy(package, bin_dir, log, env)

    assert result.returncode != 0
    assert setting in result.stderr
    assert not log.exists()
    assert not (package / "wrangler.deploy.jsonc").exists()
    for secret in ("re-value-789", "alpha-value-123"):
        assert secret not in result.stdout + result.stderr


def test_auth_gateway_config_requires_the_resend_key_secret():
    assert "RESEND_API_KEY" in load_jsonc(AUTH_GATEWAY_CONFIG)["secrets"]["required"]


def test_auth_gateway_config_takes_the_email_sender_from_the_environment():
    assert load_jsonc(AUTH_GATEWAY_CONFIG)["vars"]["AUTH_EMAIL_FROM"] == "${AUTH_EMAIL_FROM}"
