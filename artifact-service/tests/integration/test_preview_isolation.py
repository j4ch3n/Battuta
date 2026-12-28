"""The app preview of a storage app runs with no external network.

Opt-in (BATTUTA_PREVIEW_ISOLATION=1); it does not run in CI, whose runners cannot be relied on for unprivileged
network namespaces. When requested and the isolation tools or the installed starter dependencies are missing, the test
fails rather than skips. The preview and a file upload/list/read/delete cycle run under `bwrap --unshare-net` with
strace recording every connect and send; any non-loopback attempt, or any DNS (port 53) attempt, fails the test. A
control runs the same preview with the Request.cf switch removed and must be caught by the same detector.
"""

import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

import battuta_artifacts
from battuta_artifacts.cli import main
from battuta_artifacts.registry import Registry, migrate

pytestmark = pytest.mark.integration

REQUESTED = os.environ.get("BATTUTA_PREVIEW_ISOLATION") == "1"
requested = pytest.mark.skipif(not REQUESTED, reason="set BATTUTA_PREVIEW_ISOLATION=1 (needs bwrap, strace, installed starter dependencies)")
DRIVER = Path(__file__).with_name("preview_isolation_driver.py")
STARTER = Path(battuta_artifacts.__file__).parent / "starters" / "app"
PROJECT, ARTIFACT = "procurement", "sizing"
ADDRESS = re.compile(r'sa_family=(AF_INET6?)[^}]*?sin6?_port=htons\((\d+)\)[^}]*?'
                     r'(?:inet_addr\("([^"]+)"\)|inet_pton\(AF_INET6, "([^"]+)")')


def attempts(trace: str) -> list[dict]:
    """Every connect/send in a strace log aimed at an IP address (unix sockets and disconnects are not network)."""
    found = []
    for line in trace.splitlines():
        call = re.search(r"\b(connect|sendto|sendmsg|sendmmsg)\(", line)
        match = ADDRESS.search(line)
        if call and match:
            host = match.group(3) or match.group(4)
            address = ipaddress.ip_address(host)
            address = getattr(address, "ipv4_mapped", None) or address
            found.append({"call": call.group(1), "host": host, "port": int(match.group(2)),
                          "loopback": address.is_loopback})
    return found


def violations(trace: str) -> list[dict]:
    """A non-loopback attempt, or any DNS attempt (port 53, even to a loopback resolver)."""
    return [a for a in attempts(trace) if not a["loopback"] or a["port"] == 53]


@pytest.mark.parametrize("line, expected", [
    ('1 connect(4, {sa_family=AF_INET, sin_port=htons(9001), sin_addr=inet_addr("127.0.0.1")}, 16) = 0', []),
    ('1 connect(4, {sa_family=AF_INET6, sin6_port=htons(80), sin6_flowinfo=htonl(0), inet_pton(AF_INET6, "::1", '
     '&sin6_addr), sin6_scope_id=0}, 28) = 0', []),
    ('1 connect(4, {sa_family=AF_UNIX, sun_path="/var/run/nscd/socket"}, 110) = -1 ENOENT', []),
    ('1 connect(4, {sa_family=AF_UNSPEC, sa_data="\\0"}, 16) = 0', []),
    ('1 connect(4, {sa_family=AF_INET, sin_port=htons(443), sin_addr=inet_addr("104.16.1.1")}, 16) = -1 ENETUNREACH',
     ["104.16.1.1"]),
    ('1 connect(4, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("127.0.0.53")}, 16) = 0', ["127.0.0.53"]),
    ('1 connect(4, {sa_family=AF_INET6, sin6_port=htons(53), sin6_flowinfo=htonl(0), inet_pton(AF_INET6, '
     '"fd7a:115c:a1e0::53", &sin6_addr), sin6_scope_id=0}, 28) = -1 ENETUNREACH', ["fd7a:115c:a1e0::53"]),
    ('1 sendto(5, "q", 1, 0, {sa_family=AF_INET, sin_port=htons(53), sin_addr=inet_addr("8.8.8.8")}, 16) = -1',
     ["8.8.8.8"]),
    ('1 sendto(4, "HTTP/1.1 200 OK", 74, MSG_NOSIGNAL, NULL, 0) = 74', []),
])
def test_detector_classifies_attempts(line, expected):
    assert [a["host"] for a in violations(line)] == expected


@pytest.fixture(scope="module")
def isolation():
    if not REQUESTED:
        pytest.skip("opt-in")
    problems = []
    for tool in ("bwrap", "strace", "pnpm"):
        if not shutil.which(tool):
            problems.append(f"{tool} is not installed")
    if shutil.which("bwrap"):
        probe = subprocess.run(["bwrap", "--unshare-net", "--ro-bind", "/", "/", "--dev", "/dev", "true"],
                               capture_output=True, text=True)
        if probe.returncode:
            problems.append(f"bwrap cannot create a network namespace: {probe.stderr.strip()}")
    if not (STARTER / "node_modules" / ".bin" / "vite").exists():
        problems.append(f"starter dependencies are not installed: run `pnpm install --frozen-lockfile` in {STARTER}")
    if problems:
        pytest.fail("BATTUTA_PREVIEW_ISOLATION=1 was requested but isolation cannot run: " + "; ".join(problems))


@pytest.fixture(scope="module")
def storage_app(isolation, tmp_path_factory):
    """A storage app made by the real init (installs stubbed), with the starter's installed dependencies copied in."""
    home = tmp_path_factory.mktemp("isolation").resolve()
    database = home / "registry.sqlite3"
    project = home / ".battuta/projects" / PROJECT
    (project / "code").mkdir(parents=True)
    (project / "project.yaml").write_text(
        json.dumps({"version": 1, "linear": {"project_id": None, "team_id": None}, "github": {"repository": None}}))
    env = {"HOME": str(home), "BATTUTA_ARTIFACT_DB": str(database), "LINEAR_API_TOKEN": "",
           "BATTUTA_PRIVATE_ARTIFACT_BASE_URL": "https://example.test/artifacts"}
    with pytest.MonkeyPatch.context() as patcher:
        for name, value in env.items():
            patcher.setenv(name, value)
        migrate(database)
        with patch("battuta_artifacts.runner.run"):  # No pnpm install: dependencies are copied below.
            result = CliRunner().invoke(main, ["init", ARTIFACT, "--project", PROJECT, "--title", "Sizing",
                                               "--description", "Evidence", "--kind", "app", "--storage", "--json"])
        assert result.exit_code == 0, result.output
        item = Registry(database).project_artifact(PROJECT, ARTIFACT)
    assert item["has_storage"]
    folder = Path(item["source_root"])
    subprocess.run(["cp", "-a", "--reflink=auto", str(STARTER / "node_modules"), str(folder / "node_modules")], check=True)
    return {"home": home, "database": database, "folder": folder}


def run_sandboxed(app, mode):
    """Run the driver under no-network bwrap and strace; returns (driver result, strace text, vite log text)."""
    folder, home = app["folder"], app["home"]
    shutil.rmtree(folder / "node_modules" / ".mf", ignore_errors=True)  # A cached Request.cf would hide the fetch.
    shutil.rmtree(folder / ".wrangler", ignore_errors=True)
    trace = home / f"{mode}-strace.txt"
    env = {"PATH": os.pathsep.join([os.path.dirname(shutil.which("pnpm")), "/usr/bin", "/bin"]),
           "HOME": str(home), "BATTUTA_ARTIFACT_DB": str(app["database"])}
    command = ["bwrap", "--unshare-net", "--unshare-pid", "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev",
               "--proc", "/proc", "--tmpfs", "/tmp", "--bind", str(home), str(home),
               "strace", "-f", "-qq", "-e", "trace=connect,sendto,sendmsg,sendmmsg", "-o", str(trace),
               sys.executable, str(DRIVER), PROJECT, ARTIFACT, mode]
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=480)
    lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
    assert lines, f"driver gave no result (exit {done.returncode}):\n{done.stdout}\n{done.stderr}"
    log = folder / ".battuta/preview/vite.log"
    return json.loads(lines[-1][7:]), trace.read_text(), log.read_text(errors="replace") if log.exists() else ""


def summary(name, result, trace):
    found = attempts(trace)
    print(f"RUN {name} started={result['started']} ready={result['ready']} attempts={len(found)} "
          f"loopback={sum(a['loopback'] for a in found)} non_loopback={sum(not a['loopback'] for a in found)} "
          f"dns={sum(a['port'] == 53 for a in found)}")
    for entry in violations(trace):
        print(f"  VIOLATION {entry}")


@requested
def test_storage_preview_makes_no_external_connection(storage_app):
    result, trace, log = run_sandboxed(storage_app, "real")
    summary("preview-isolation-real", result, trace)

    assert result["ready"], f"preview never became ready:\n{log[-2000:]}"
    cycle = result["cycle"]
    assert cycle["put"] == 201
    assert cycle["listed"] == ["isolation.txt"]
    assert cycle["read"] == [200, "hello local r2"]
    assert cycle["delete"] == 200
    assert cycle["listed_after"] == []
    assert cycle["read_after_delete"] == 404
    assert attempts(trace), "the detector saw no loopback traffic at all, so it is not recording"
    assert violations(trace) == []
    assert "Request.cf" not in log


@requested
def test_control_without_the_switch_is_detected(storage_app):
    result, trace, log = run_sandboxed(storage_app, "control")
    summary("preview-isolation-control", result, trace)

    assert violations(trace), "the detector did not see the Request.cf fetch with the switch removed"
    assert any(a["port"] == 53 for a in violations(trace)), "the Request.cf fetch starts with a DNS lookup"
    assert "Request.cf" in log
