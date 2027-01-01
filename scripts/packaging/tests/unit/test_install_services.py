"""Service generation selects workers without activating or exposing credentials."""

import shlex
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock

import click
import pytest

from battuta_packaging import services


@pytest.fixture
def deployment(tmp_path, monkeypatch):
    """The bot setup boundary reads a private env and selects three workers."""
    env_file = tmp_path / ".env.prod"
    env_file.write_text("")
    values = {f"BATTUTA_WORKER_{n}_TYPE": "coder" for n in (1, 2, 3)} | {"COS_TELEGRAM_TOKEN": "private-sentinel"}
    monkeypatch.setattr(services, "read_env", MagicMock(return_value=values))
    monkeypatch.setattr(services, "deployment_workers", MagicMock(return_value=["worker-1", "worker-2", "worker-3"]))
    monkeypatch.setattr(services, "worker_environment", MagicMock(return_value={"BATTUTA_WORKER_TYPE": "coder"}))
    monkeypatch.setattr(services, "required", MagicMock())
    # By default the host has no docker group; docker_host() overrides it per test.
    monkeypatch.setattr(services, "grp", SimpleNamespace(getgrnam=MagicMock(side_effect=KeyError("docker"))))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(services, "check_node", lambda *a: {})
    monkeypatch.setattr(services.subprocess, "check_output", lambda *a, **k: str(tmp_path / "tool-bin") + "\n")
    monkeypatch.setattr(services.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout=""))
    (tmp_path / "tool-bin").mkdir()
    (tmp_path / "tool-bin/notebooklm-mcp").write_text("")
    (tmp_path / "tool-bin/litellm").write_text("")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home/.battuta").mkdir(parents=True)
    (tmp_path / "home/.battuta/.env.litellm").write_text("GEMINI_API_KEY=upstream-sentinel\n")
    return tmp_path / "release", env_file, Path("/tools/node"), tmp_path / "config/systemd/user"


@pytest.mark.parametrize("count", [0, 1, 3], ids=lambda count: f"{count}-workers")
def test_selected_units_are_private_and_never_activated(deployment, count, capsys):
    root, env, node, units = deployment
    services.deployment_workers.return_value = [f"worker-{n}" for n in range(1, count + 1)]
    services.install_services(root, env_file=env, node=node)
    before = {p.name: p.read_bytes() for p in units.iterdir()}
    services.install_services(root, env_file=env, node=node)
    assert {p.name: p.read_bytes() for p in units.iterdir()} == before
    assert services.worker_environment.call_count == 2 * count
    text = b"".join(before.values()).decode()
    assert "private-sentinel" not in text
    worker = before["battuta-worker@.service"].decode()
    assert "worker-%i" in worker
    assert "--mode service" in worker
    assert "--env-file" in worker
    doc = before["battuta-doc.service"].decode()
    assert "run-component --component doc" in doc and "UMask=0077" in doc
    assert f"ReadWritePaths={Path.home()}/.battuta/doc-service" in doc and "ProtectHome=read-only" in doc
    location = before["battuta-location.service"].decode()
    assert "run-component --component location" in location and "UMask=0077" in location
    assert f"ReadWritePaths={Path.home()}/.battuta/location-service" in location and "ProtectHome=read-only" in location
    herald = before["battuta-herald.service"].decode()
    assert "run-component --component herald" in herald and "UMask=0077" in herald
    assert "ProtectHome=read-only" not in herald
    colab = before["battuta-colab.service"].decode()
    assert "run-component --component colab" in colab and "UMask=0077" in colab
    assert "ProtectHome=read-only" not in colab
    assert f"{Path.home()}/.local/bin" in colab
    notebooklm = before["battuta-notebooklm.service"].decode()
    assert "--transport http --host 127.0.0.1 --port 8999" in notebooklm and "notebooklm-mcp" in notebooklm
    assert not (units / "default.target.wants").exists()
    assert ("battuta-worker@3.service" in capsys.readouterr().out) == (count == 3)


@pytest.mark.parametrize(("unit", "tool", "pin"), [("notebooklm", "notebooklm-mcp", "notebooklm-py"), ("litellm", "litellm", r"litellm\[proxy\]")])
def test_upstream_tool_service_is_main_only_and_needs_the_pinned_tool(deployment, tmp_path, unit, tool, pin):
    root, env, node, units = deployment
    services.install_services(root, env_file=env, node=node, deployment="influencer")
    assert not (units / f"battuta-{unit}.service").exists()
    written = set(units.iterdir())
    (tmp_path / "tool-bin" / tool).unlink()
    with pytest.raises(click.ClickException, match=pin):
        services.install_services(root, env_file=env, node=node)
    assert set(units.iterdir()) == written


def test_litellm_unit_loads_only_its_own_keys_and_starts_before_its_callers(deployment, capsys):
    root, env, node, units = deployment
    services.install_services(root, env_file=env, node=node)
    litellm = (units / "battuta-litellm.service").read_text()
    assert f"EnvironmentFile={Path.home()}/.battuta/.env.litellm" in litellm and str(env.resolve()) not in litellm
    assert f"--config {root.resolve()}/litellm-proxy/config.yaml --host 127.0.0.1 --port 8908" in litellm
    assert "DISABLE_ADMIN_UI=True" in litellm and "ProtectHome=read-only" in litellm and "UMask=0077" in litellm
    assert "upstream-sentinel" not in "".join(path.read_text() for path in units.iterdir())
    for caller in ("studio", "herald"):
        assert "After=network-online.target battuta-litellm.service" in (units / f"battuta-{caller}.service").read_text()
    assert "battuta-litellm.service" in capsys.readouterr().out


@pytest.mark.parametrize("symlink", [False, True], ids=["custom-file", "symlink"])
def test_conflicting_units_preflight_before_writes(deployment, symlink):
    root, env, node, units = deployment
    units.mkdir(parents=True)
    custom = units / "battuta-manager.service"
    if symlink:
        custom.symlink_to(env)
    else:
        custom.write_text("custom")
    with pytest.raises(click.ClickException):
        services.install_services(root, env_file=env, node=node)
    assert len(list(units.iterdir())) == 1
    if symlink:
        with pytest.raises(click.ClickException):
            services.install_services(root, env_file=env, node=node, replace=True)


def test_excess_running_worker_is_not_stopped(deployment, monkeypatch):
    root, env, node, units = deployment
    monkeypatch.setattr(services.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stdout="battuta-worker@4.service loaded active running worker\n"))
    with pytest.raises(click.ClickException, match="worker"):
        services.install_services(root, env_file=env, node=node)
    assert not units.exists()


def test_influencer_installs_only_worker_service(deployment, capsys):
    root, env, node, units = deployment
    services.deployment_workers.return_value = ["worker-1"]
    services.install_services(root, env_file=env, node=node, deployment="influencer")
    services.deployment_workers.assert_called_with(ANY, ANY, "influencer")
    assert {p.name for p in units.iterdir()} == {"battuta-worker@.service"}
    assert "battuta-memory.service" not in (units / "battuta-worker@.service").read_text()
    output = capsys.readouterr().out
    assert "battuta-worker@1.service" in output
    assert "battuta-cos.service" not in output and "battuta-manager.service" not in output


def test_studio_unit_has_model_preflight_and_writable_root(deployment, capsys):
    root, env, node, units = deployment
    services.install_services(root, env_file=env, node=node)
    studio = (units / "battuta-studio.service").read_text()
    data = f"{Path.home()}/.battuta/studio-service"
    assert "verify-studio-models" in studio
    assert f"ExecStartPre=+/usr/bin/install -d -m 0700 {data}" in studio
    assert f"ReadWritePaths={data}" in studio
    assert "run-component --component studio" in studio and "ProtectHome=read-only" in studio
    output = capsys.readouterr().out
    assert "battuta-studio.service" in output


def test_influencer_bundle_has_no_location_or_herald_services(deployment):
    root, env, node, units = deployment
    services.install_services(root, env_file=env, node=node, deployment="influencer")
    assert not (units / "battuta-location.service").exists()
    assert not (units / "battuta-herald.service").exists()


def test_missing_litellm_keys_file_stops_before_writes(deployment):
    root, env, node, units = deployment
    (Path.home() / ".battuta/.env.litellm").unlink()
    with pytest.raises(click.ClickException, match="env.litellm"):
        services.install_services(root, env_file=env, node=node)
    assert not units.exists()
    services.install_services(root, env_file=env, node=node, deployment="influencer")


def _caravan_checkout(root: Path) -> None:
    (root / "battuta-caravan/node_modules").mkdir(parents=True)
    (root / "battuta-caravan/package.json").write_text("{}")


def _caravan_proxy_file(mode: int = 0o600) -> None:
    path = Path.home() / ".battuta/.env.caravan"
    path.write_text("BATTUTA_CARAVAN_PROXY_URL=proxy-sentinel\n")
    path.chmod(mode)


def test_caravan_unit_reads_its_proxy_from_a_private_file_only(deployment, capsys):
    root, env, node, units = deployment
    _caravan_checkout(root)
    _caravan_proxy_file()
    services.install_services(root, env_file=env, node=node)
    caravan = (units / "battuta-caravan.service").read_text()
    assert f"EnvironmentFile={Path.home()}/.battuta/.env.caravan" in caravan and str(env.resolve()) not in caravan
    assert f"ExecStart={node} {root.resolve()}/battuta-caravan/src/main.ts" in caravan
    assert "NoNewPrivileges=true" in caravan and "ProtectHome=read-only" in caravan and "UMask=0077" in caravan
    assert "proxy-sentinel" not in "".join(path.read_text() for path in units.iterdir())
    assert "battuta-caravan.service" in capsys.readouterr().out


@pytest.mark.parametrize(("missing", "match"), [("dependencies", "battuta-caravan dependencies"), ("proxy-file", "env.caravan")], ids=["dependencies", "proxy-file"])
def test_caravan_preflight_stops_before_writes(deployment, missing, match):
    root, env, node, units = deployment
    _caravan_checkout(root)
    _caravan_proxy_file()
    if missing == "dependencies":
        (root / "battuta-caravan/node_modules").rmdir()
    else:
        (Path.home() / ".battuta/.env.caravan").unlink()
    with pytest.raises(click.ClickException, match=match):
        services.install_services(root, env_file=env, node=node)
    assert not units.exists()


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o400, 0o666], ids=lambda mode: oct(mode))
def test_caravan_proxy_file_must_be_mode_0600_and_nothing_is_written(deployment, mode):
    root, env, node, units = deployment
    _caravan_checkout(root)
    _caravan_proxy_file(mode)
    with pytest.raises(click.ClickException, match="mode 0600"):
        services.install_services(root, env_file=env, node=node)
    assert not units.exists()
    assert (Path.home() / ".battuta/.env.caravan").stat().st_mode & 0o777 == mode


def test_influencer_installs_no_caravan_unit_even_with_the_reader_present(deployment):
    root, env, node, units = deployment
    _caravan_checkout(root)
    _caravan_proxy_file()
    services.install_services(root, env_file=env, node=node, deployment="influencer")
    assert not (units / "battuta-caravan.service").exists()


@pytest.fixture
def docker_host(monkeypatch):
    """Stub the docker group and the login packaging runs as; member=False keeps the group without the user."""

    def configure(*, member: bool, gid: int = 999, primary: str = "opc") -> None:
        docker_group = SimpleNamespace(gr_gid=gid, gr_mem=["opc"] if member else ["someone-else"])
        account = SimpleNamespace(pw_name="opc", pw_gid=1000)
        primary_group = SimpleNamespace(gr_name=primary)
        monkeypatch.setattr(services, "grp", SimpleNamespace(getgrnam=MagicMock(return_value=docker_group), getgrgid=MagicMock(return_value=primary_group)))
        monkeypatch.setattr(services, "pwd", SimpleNamespace(getpwuid=MagicMock(return_value=account)))

    return configure


def _exec_start(units: Path, name: str) -> str:
    lines = (units / f"battuta-{name}.service").read_text().splitlines()
    return next(line for line in lines if line.startswith("ExecStart="))


def _command(units: Path, root: Path, env: Path, node: Path, bot: str) -> str:
    tools = units.parents[2] / "tool-bin"
    return shlex.join([str(tools / "battuta-packaging"), "run-bot", "--root", str(root.resolve()), "--bot", bot, "--env-file", str(env.resolve()), "--node", str(node.resolve()), "--mode", "service"])


def _script_argv(exec_start: str, group: str = "opc") -> list[str]:
    """Undo systemd's quoting, then the two shell layers that sg docker and sg <primary group> start."""
    outer = shlex.split(exec_start.removeprefix("ExecStart="))
    assert outer[:3] == ["/usr/bin/sg", "docker", "-c"]
    inner = shlex.split(outer[3])
    assert inner[:4] == ["exec", "sg", group, "-c"]
    return shlex.split(inner[4])


def test_cos_and_worker_units_reach_docker_through_sg_keeping_the_login_group(deployment, docker_host):
    root, env, node, units = deployment
    docker_host(member=True)
    services.install_services(root, env_file=env, node=node)
    for name, bot in (("cos", "cos-bot"), ("worker@", "worker-%i")):
        assert _script_argv(_exec_start(units, name)) == ["/usr/bin/script", "-q", "-e", "-c", _command(units, root, env, node, bot), "/dev/null"]


def test_manager_unit_keeps_plain_exec_start_even_when_docker_is_available(deployment, docker_host):
    root, env, node, units = deployment
    docker_host(member=True)
    services.install_services(root, env_file=env, node=node)
    assert _exec_start(units, "manager") == f'ExecStart=/usr/bin/script -q -e -c "{_command(units, root, env, node, "manager-bot")}" /dev/null'


@pytest.mark.parametrize("member", [None, False], ids=["no-docker-group", "not-a-member"])
def test_hosts_without_docker_membership_keep_plain_units(deployment, docker_host, member):
    root, env, node, units = deployment
    if member is not None:
        docker_host(member=member)
    services.install_services(root, env_file=env, node=node)
    for name, bot in (("cos", "cos-bot"), ("manager", "manager-bot"), ("worker@", "worker-%i")):
        assert _exec_start(units, name) == f'ExecStart=/usr/bin/script -q -e -c "{_command(units, root, env, node, bot)}" /dev/null'
        assert "sg docker" not in (units / f"battuta-{name}.service").read_text()


def test_primary_group_alone_keeps_units_identical_to_the_no_group_output(deployment, docker_host):
    root, env, node, units = deployment
    services.install_services(root, env_file=env, node=node)
    without_group = {p.name: p.read_bytes() for p in units.iterdir()}
    docker_host(member=False, gid=1000)
    services.install_services(root, env_file=env, node=node)
    assert {p.name: p.read_bytes() for p in units.iterdir()} == without_group
    assert "sg docker" not in "".join(text.decode() for text in without_group.values())


def test_inner_sg_uses_the_primary_group_name_not_the_login(deployment, docker_host):
    root, env, node, units = deployment
    docker_host(member=True, primary="users")
    services.install_services(root, env_file=env, node=node)
    services.grp.getgrgid.assert_called_with(1000)
    for name, bot in (("cos", "cos-bot"), ("worker@", "worker-%i")):
        command = _command(units, root, env, node, bot)
        script = f'/usr/bin/script -q -e -c "{command}" /dev/null'
        escaped = f"exec sg users -c {shlex.quote(script)}".replace("\\", "\\\\").replace('"', '\\"')
        assert _exec_start(units, name) == f'ExecStart=/usr/bin/sg docker -c "{escaped}"'
        assert _script_argv(_exec_start(units, name), group="users") == ["/usr/bin/script", "-q", "-e", "-c", command, "/dev/null"]
