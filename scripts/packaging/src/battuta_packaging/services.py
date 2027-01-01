"""Generate explicit user units without starting or enabling any service."""

import grp
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import tempfile

import click
from bot_setup.env import read_env, required
from bot_setup.instances import deployment_workers, worker_environment

from .runtime import check_node

LITELLM_INSTALL_HINT = "Install litellm[proxy]==1.115.1 with uv tool before installing the main services"


def _docker_primary_group() -> str | None:
    """Return the name of this user's primary group when the docker group exists and lists the user as a member.

    A primary-group match alone does not count: sg docker needs the user listed in the group.
    """
    try:
        docker = grp.getgrnam("docker")
        account = pwd.getpwuid(os.getuid())
        primary = grp.getgrgid(account.pw_gid).gr_name
    except KeyError:
        return None
    return primary if account.pw_name in docker.gr_mem else None


def _docker_execstart(command: str, primary_group: str) -> str:
    """Run script with the primary group restored after sg adds docker.

    systemd unquotes the outer double quotes, so backslashes and quotes are escaped for it. The shell that
    sg docker starts runs exec sg <primary group>, and that shell runs script. % is left alone: the worker unit uses %i.
    """
    script = f'/usr/bin/script -q -e -c "{command}" /dev/null'
    inner = f"exec sg {shlex.quote(primary_group)} -c {shlex.quote(script)}"
    escaped = inner.replace("\\", "\\\\").replace('"', '\\"')
    return f'/usr/bin/sg docker -c "{escaped}"'


def install_services(root: Path, *, env_file: Path, node: Path, replace: bool = False, deployment: str = "main") -> None:
    root, env_file, node = root.resolve(), env_file.resolve(), node.resolve()
    values = read_env(env_file)
    workers = deployment_workers(values, env_file, deployment)
    for worker in workers:
        worker_environment(root, values, env_file, worker)
    if deployment == "main":
        # Pi only logs a failing extension hook, so CoS would run without Spark; stop here instead.
        required(values, "SPARK_LOCAL_TOKEN", env_file)
    check_node(root, node)
    try:
        tools = Path(subprocess.check_output(["uv", "tool", "dir", "--bin"], text=True).strip())
        uv = shutil.which("uv")
        if not uv or not tools.is_absolute():
            raise ValueError("uv")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise click.ClickException("Resolve uv and its tool directory before installing services") from error
    for path in (root, env_file, node, tools, Path(uv).parent, Path.home()):
        if re.search(r"[^a-zA-Z0-9_./-]", str(path)):
            raise click.ClickException("Service paths must not contain spaces or systemd special characters")
    if deployment == "main" and not (tools / "notebooklm-mcp").is_file():
        raise click.ClickException("Install notebooklm-py[mcp,headless]==0.8.7 with uv tool before installing the main services")
    # The proxy's upstream keys live only in their own file, never in the bots' environment.
    litellm_env = Path.home() / ".battuta/.env.litellm"
    if deployment == "main" and not (tools / "litellm").is_file():
        raise click.ClickException(LITELLM_INSTALL_HINT)
    if deployment == "main" and (litellm_env.is_symlink() or not litellm_env.is_file()):
        raise click.ClickException(f"Create {litellm_env} from {root / 'litellm-proxy/.env.example'} before installing the main services")
    # The main bundle runs Caravan from the installed root, which validation requires; the influencer bundle gets no Caravan unit.
    caravan_root = root / "battuta-caravan"
    caravan = deployment == "main" and (caravan_root / "package.json").is_file()
    caravan_env = Path.home() / ".battuta/.env.caravan"
    if caravan and not (caravan_root / "node_modules").is_dir():
        raise click.ClickException("Run install-runtime before installing the main services; it installs the battuta-caravan dependencies")
    if caravan and (caravan_env.is_symlink() or not caravan_env.is_file()):
        raise click.ClickException(f"Create {caravan_env} from {caravan_root / '.env.example'} before installing the main services")
    if caravan and stat.S_IMODE(caravan_env.stat().st_mode) != 0o600:
        raise click.ClickException(f"Set {caravan_env} to mode 0600 before installing the main services; nothing was written")
    active = subprocess.run(["systemctl", "--user", "list-units", "battuta-worker@*.service", "--all", "--plain", "--no-legend"], capture_output=True, text=True)
    if active.returncode:
        raise click.ClickException("Cannot inspect existing worker services")
    expected = {f"battuta-worker@{name.removeprefix('worker-')}.service" for name in workers}
    for line in active.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[2] in {"active", "activating", "deactivating"} and fields[0] not in expected:
            raise click.ClickException("A running worker is not selected by BATTUTA_WORKER_<N>_TYPE; ask the owner before changing services")
    path_value = os.pathsep.join(map(str, (node.parent, tools, Path(uv).parent, Path("/usr/local/bin"), Path("/usr/bin"), Path("/bin"))))
    executable = tools / "battuta-packaging"
    units = {}
    # One unit serves every worker type; run-bot changes into the instance's selected profile.
    bots = [("worker@", "worker-%i", "")]
    if deployment == "main":
        bots = [("cos", "cos-bot", "cos-bot"), ("manager", "manager-bot", "manager-bot"), *bots]
    docker_group = _docker_primary_group()
    for name, bot, profile in bots:
        command = shlex.join([str(executable), "run-bot", "--root", str(root), "--bot", bot, "--env-file", str(env_file), "--node", str(node), "--mode", "service"])
        execstart = f'/usr/bin/script -q -e -c "{command}" /dev/null'
        if docker_group and name in ("cos", "worker@"):
            # Docker access is for CoS and workers only; Manager's unit keeps the plain form.
            execstart = _docker_execstart(command, docker_group)
        dependencies = "network-online.target battuta-memory.service battuta-herald.service" if deployment == "main" else "network-online.target"
        units[f"battuta-{name}.service"] = f'''[Unit]
Description=Battuta {name} bot
After={dependencies}
Wants={dependencies}

[Service]
Type=simple
WorkingDirectory={root / "bots" / profile}
Environment="PATH={path_value}"
UMask=0077
ExecStart={execstart}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
'''
    components = ("memory", "artifacts", "studio", "doc", "location", "herald", "colab") if deployment == "main" else ()
    for component in components:
        # Memory runs Claude Code, Herald runs uv/CLI drill subprocesses, and Colab runs the owner's Colab CLI
        # (its sign-in lives under HOME, and the CLI is installed in ~/.local/bin); they keep HOME writable.
        extra = "" if component in ("memory", "herald", "colab") else "NoNewPrivileges=true\nProtectSystem=strict\nProtectHome=read-only\n"
        unit_path = f"{path_value}:{Path.home() / '.local' / 'bin'}" if component == "colab" else path_value
        preflight = ""
        if component == "studio":
            data = Path.home() / ".battuta/studio-service"
            preflight = f"ExecStartPre={executable} verify-studio-models\nExecStartPre=+/usr/bin/install -d -m 0700 {data}\n"
            extra += f"ReadWritePaths={data}\n"
        if component in ("doc", "location"):
            data = Path.home() / ".battuta" / f"{component}-service"
            # "+" runs the directory creation outside the sandbox that makes the rest of $HOME read-only
            preflight = f"ExecStartPre=+/usr/bin/install -d -m 0700 {data}\n"
            extra += f"ReadWritePaths={data}\n"
        if component == "doc":
            extra += f"Environment=HF_HOME={data}/hf\nEnvironment=XDG_CACHE_HOME={data}/cache\n"
        # Studio and Herald send their model calls through the proxy.
        after = "network-online.target battuta-litellm.service" if component in ("studio", "herald") else "network-online.target"
        units[f"battuta-{component}.service"] = f'''[Unit]
Description=Battuta {component}
After={after}
Wants={after}

[Service]
Type=simple
Environment="PATH={unit_path}"
Environment=HOME={Path.home()}
Environment=PYTHONDONTWRITEBYTECODE=1
UMask=0077
{preflight}ExecStart={executable} run-component --component {component} --env-file {env_file}
Restart=on-failure
RestartSec=5
{extra}
[Install]
WantedBy=default.target
'''
    if deployment == "main":
        # Upstream proxy run directly from the pinned tool install: no database, admin UI or API docs, and only its own keys.
        units["battuta-litellm.service"] = f'''[Unit]
Description=Battuta LiteLLM model proxy
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Environment="PATH={path_value}"
Environment=HOME={Path.home()}
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=DISABLE_ADMIN_UI=True
Environment=NO_DOCS=True
Environment=NO_OPENAPI=True
EnvironmentFile={litellm_env}
UMask=0077
ExecStart={tools / "litellm"} --config {root / "litellm-proxy/config.yaml"} --host 127.0.0.1 --port 8908
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only

[Install]
WantedBy=default.target
'''
        # Upstream server run directly from the pinned tool install; no Battuta wrapper. It keeps the operator's HOME so cookie refresh can write its profile.
        units["battuta-notebooklm.service"] = f'''[Unit]
Description=Battuta NotebookLM MCP server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
Environment="PATH={path_value}"
Environment=HOME={Path.home()}
Environment=PYTHONDONTWRITEBYTECODE=1
UMask=0077
ExecStart={tools / "notebooklm-mcp"} --transport http --host 127.0.0.1 --port 8999
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
'''
    if caravan:
        # Node runs the TypeScript entry point directly. The proxy URL comes only from its private file, which only this unit loads.
        units["battuta-caravan.service"] = f'''[Unit]
Description=Battuta Caravan link reader
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={caravan_root}
Environment="PATH={path_value}"
Environment=HOME={Path.home()}
UMask=0077
EnvironmentFile={caravan_env}
ExecStart={node} {caravan_root / "src/main.ts"}
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=read-only

[Install]
WantedBy=default.target
'''
    directory =Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user"
    for parent in (directory.parent.parent, directory.parent, directory):
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise click.ClickException(f"Unsafe service directory: {parent}")
    for name, content in units.items():
        target = directory / name
        if target.is_symlink() or (target.exists() and (not target.is_file() or (not replace and target.read_text() != content))):
            raise click.ClickException(f"Conflicting service file: {target}; ask the owner before replacement")
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in units.items():
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as output:
            temporary = Path(output.name)
            try:
                output.write(content)
                output.close()
                temporary.replace(directory / name)
            finally:
                temporary.unlink(missing_ok=True)
    selected = [*(f"battuta-{component}.service" for component in components)]
    if deployment == "main":
        selected.extend(["battuta-litellm.service", "battuta-cos.service", "battuta-manager.service", "battuta-notebooklm.service"])
    if caravan:
        selected.append("battuta-caravan.service")
    selected.extend(sorted(expected))
    click.echo("Installed units without activation. After owner approval:\nsystemctl --user daemon-reload\nsystemctl --user enable --now " + " ".join(selected))
