"""Opt-in actual artifact installation; never start bots or invoke models."""

from email import message_from_bytes
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

import pytest

from release_install_env import remove_installs, tool_environment

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("BATTUTA_RELEASE_ASSETS"), reason="Release artifact installation is opt-in"),
]

COMMANDS = {
    "battuta-project": "battuta-project",
    "battuta-artifacts": "battuta-artifact",
    "battuta-memory": "battuta-memory",
    "battuta-studio": "battuta-studio",
    "battuta-doc": "battuta-doc",
    "battuta-location": "battuta-location",
    "battuta-herald": "battuta-herald",
    "battuta-colab": "battuta-colab",
    "battuta-marketing": "battuta-marketing",
    "battuta-bot-setup": "battuta-bot-setup",
    "battuta-packaging": "battuta-packaging",
}
# Library wheels have no command; they are installed only inside the tools that depend on them.
LIBRARIES = {"battuta-redact"}


def wheel_metadata(wheel):
    with zipfile.ZipFile(wheel) as archive:
        return message_from_bytes(archive.read(next(name for name in archive.namelist() if name.endswith("/METADATA"))))


@pytest.fixture
def installs_removed(tmp_path):
    """Remove the tool and runtime installs this test creates, on pass or fail; logs and stubs stay in tmp_path."""
    yield
    remove_installs(tmp_path)


@pytest.mark.usefixtures("installs_removed")
def test_verified_artifacts_install_without_source_or_constraints(tmp_path):
    assets = Path(os.environ["BATTUTA_RELEASE_ASSETS"]).resolve()
    tag = os.environ["BATTUTA_RELEASE_TAG"]
    platform = os.environ["BATTUTA_RELEASE_PLATFORM"]
    archive = f"battuta-{tag}-{platform}-arm64.tar.gz"
    influencer = platform == "raspberry-pi"
    env = {key: value for key, value in os.environ.items() if key not in {"VIRTUAL_ENV", "PYTHONPATH", "UV_PROJECT_ENVIRONMENT", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_PYTHON_PREFERENCE"}}
    # A provided cache only reuses downloads; tool environments stay fresh under the work directory.
    env.update(HOME=str(tmp_path / "home"), UV_CACHE_DIR=os.environ.get("UV_CACHE_DIR", str(tmp_path / "cache")), XDG_CONFIG_HOME=str(tmp_path / "config"), XDG_DATA_HOME=str(tmp_path / "data"), LINEAR_API_TOKEN="fixture")
    Path(env["HOME"]).mkdir()
    # Third-party CLIs are stubbed: the clean image does not ship them and the check must not touch real accounts.
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    claude_log = tmp_path / "claude-calls.log"
    claude = stubs / "claude"
    claude.write_text(f'#!/bin/sh\necho "$@" >> "{claude_log}"\nexit 0\n')
    claude.chmod(0o755)
    gh = stubs / "gh"
    gh.write_text("#!/bin/sh\nexit 0\n")
    gh.chmod(0o755)
    # No systemd in the image: report no existing units and never start one.
    systemctl = stubs / "systemctl"
    systemctl.write_text("#!/bin/sh\nexit 0\n")
    systemctl.chmod(0o755)
    env["PATH"] = f"{stubs}{os.pathsep}{env['PATH']}"
    def run(*args, **kwargs):
        return subprocess.run(args, env=kwargs.pop("env", env), cwd=tmp_path, check=True, text=True, **kwargs)
    for manifest in (assets / "python-tools-SHA256SUMS", assets / f"{archive}.sha256", assets / "herald-drills.zip.sha256"):
        for line in manifest.read_text().splitlines():
            digest, name = line.split()
            assert Path(name).name == name
            assert hashlib.sha256((assets / name).read_bytes()).hexdigest() == digest
    # Dependency wheels are digest-pinned in tool metadata and installed through it.
    wheels = [(wheel, wheel_metadata(wheel)) for wheel in assets.glob("battuta_*.whl")]
    assert {metadata["Name"] for _, metadata in wheels} == set(COMMANDS) | LIBRARIES
    assert not list(assets.glob("*-constraints.txt"))
    installed = {}
    for wheel, metadata in wheels:
        name = metadata["Name"]
        if name in LIBRARIES:
            continue
        tool_env = tool_environment(env, tmp_path, name)
        run("uv", "tool", "install", "--managed-python", "--python", "3.12", "--no-build", str(wheel), env=tool_env)
        tools = Path(tool_env["UV_TOOL_BIN_DIR"])
        environment = Path(tool_env["UV_TOOL_DIR"]) / name
        run(str(tools / COMMANDS[name]), "--help", capture_output=True, env=tool_env)
        installed[name] = (tools, environment)
    for consumer in ("battuta-herald", "battuta-artifacts"):
        assert any(path.is_dir() for path in installed[consumer][1].rglob("battuta_redact")), consumer
    # Parse requirements with the installed packaging tool, not a checkout import.
    check = '''import json,sys
from packaging.requirements import Requirement
data=json.load(sys.stdin)
for value in data['requires']:
 r=Requirement(value)
 if r.marker and not r.marker.evaluate(): continue
 name=r.name.lower().replace('_','-')
 assert name in data['versions'], name
 if not r.url: assert data['versions'][name] in r.specifier, name
'''
    for _, metadata in wheels:
        if metadata["Name"] in LIBRARIES:
            continue
        python = installed[metadata["Name"]][1] / "bin/python"
        versions = run(str(python), "-c", "import importlib.metadata as m,json; print(json.dumps({d.metadata['Name'].lower().replace('_','-'):d.version for d in m.distributions()}))", capture_output=True).stdout
        payload = json.dumps({"requires": metadata.get_all("Requires-Dist", []), "versions": json.loads(versions)})
        run(str(installed["battuta-packaging"][1] / "bin/python"), "-c", check, input=payload)
    root = tmp_path / "battuta/latest"
    packaging = str(installed["battuta-packaging"][0] / "battuta-packaging")
    node = shutil.which("node", path=env["PATH"])
    def install_bots():
        run(packaging, "extract-bots", "--archive", str(assets / archive), "--root", str(root))
        run(packaging, "install-runtime", "--root", str(root), "--node", node)
    install_bots()
    entries = [str(path.relative_to(root)) for path in (root / "bots").glob("*/.pi/extensions/*/dist/index.js")]
    assert entries
    code = "for (const name of " + json.dumps(entries) + ") { const m = await import(" + json.dumps(str(root) + "/") + "+name); if(typeof m.default !== 'function') throw new Error(name); }"
    run(node, "--input-type=module", "-e", code)
    env_file = tmp_path / ".env.prod"
    template = run(str(installed["battuta-bot-setup"][0] / "battuta-bot-setup"), "env-example", capture_output=True).stdout
    deployment = "influencer" if influencer else "main"
    services_env = tool_environment(env, tmp_path, "battuta-packaging")
    # Install-services only checks that the pinned upstream tools are present; stub them rather than installing the real packages.
    for tool in ("notebooklm-mcp", "litellm"):
        (Path(services_env["UV_TOOL_BIN_DIR"]) / tool).write_text("#!/bin/sh\nexit 0\n")
    litellm_env = Path(env["HOME"]) / ".battuta/.env.litellm"
    litellm_env.parent.mkdir(parents=True, exist_ok=True)
    litellm_env.write_text("LITELLM_MASTER_KEY=fixture\n")
    caravan_env = litellm_env.with_name(".env.caravan")
    caravan_env.write_text("BATTUTA_CARAVAN_PROXY_URL=http://127.0.0.1:9\n")
    caravan_env.chmod(0o600)
    units = Path(env["XDG_CONFIG_HOME"]) / "systemd/user"
    configure_env = env if influencer else {**env, "PATH": f"{installed['battuta-herald'][0]}{os.pathsep}{env['PATH']}"}
    def configure():
        run(str(installed["battuta-bot-setup"][0] / "battuta-bot-setup"), "configure-release", "--root", str(root), "--env-file", str(env_file), "--deployment", deployment, env=configure_env)
        run(packaging, "install-services", "--root", str(root), "--env-file", str(env_file), "--node", node, "--deployment", deployment, env=services_env)
    if influencer:
        env_file.write_text(template + "\nBATTUTA_WORKER_1_TYPE=influencer\nSUPABASE_URL=https://example.com\nSUPABASE_SECRET_KEY=fixture\nLINEAR_API_TOKEN=fixture\nCOS_TELEGRAM_TOKEN=101:fixture\nTELEGRAM_ALLOWED_USER_ID=123\n")
        configure()
        assert not (root / "skills-hub").exists()
    else:
        env_file.write_text(template + "\nBATTUTA_WORKER_1_TYPE=coder\nBATTUTA_WORKER_2_TYPE=coder\nSUPABASE_URL=https://example.com\nSUPABASE_SECRET_KEY=fixture\nLINEAR_API_TOKEN=fixture\nCOS_TELEGRAM_TOKEN=101:fixture\nTELEGRAM_ALLOWED_USER_ID=123\nSPARK_LOCAL_TOKEN=fixture\n")
        agent = Path(env["HOME"]) / ".battuta/pi-bots/cos-bot/.pi"
        agent.mkdir(parents=True)
        (agent / "settings.json").write_text("{}")
        configure()
        assert not claude_log.exists() or "mcp" not in claude_log.read_text()
        assert (Path(env["HOME"]) / ".battuta/pi-bots/worker-2/.pi/mcp.json").is_file()
        assert not (root / "skills-hub").exists()
        # Only disposable schedule/config files: no scheduler or model is running.
        settings = json.loads((root / "bots/cos-bot/.pi/settings.json").read_text())
        assert "extensions" not in settings
        assert (root / "bots/cos-bot/.pi/extensions/dream/dist/index.js").is_file()
        run(str(installed["battuta-herald"][0] / "battuta-herald"), "sync-drill", "--zip", str(assets / "herald-drills.zip"), env=configure_env)
        run(str(installed["battuta-herald"][0] / "battuta-herald"), "reconcile-system-jobs", env=configure_env)
        herald = Path(env["HOME"]) / ".battuta/herald"
        assert (herald / "herald.db").is_file()
        assert (herald / "drills/nightly-memory-dream/manifest.toml").is_file()
        run(str(installed["battuta-memory"][1] / "bin/python"), "-c", "import sqlite3, onnxruntime, tokenizers, jieba; c=sqlite3.connect(':memory:'); c.execute('create virtual table t using fts5(x)'); c.close(); assert 'CPUExecutionProvider' in onnxruntime.get_available_providers()")
    assert f"WorkingDirectory={root}/bots\n" in (units / "battuta-worker@.service").read_text()
    # Upgrade: rename latest to its tag and reinstall at the same path, so units and private state carry over.
    private = {path: path.read_bytes() for path in (Path(env["HOME"]) / ".battuta/pi-bots").rglob("*.json")}
    service_files = {path: path.read_text() for path in units.iterdir()}
    previous = root.parent / json.loads((root / "bots/release.json").read_text())["tag"]
    root.rename(previous)
    install_bots()
    configure()
    assert (previous / "bots/release.json").is_file()
    assert {path: path.read_text() for path in units.iterdir()} == service_files
    assert {path: path.read_bytes() for path in private} == private
