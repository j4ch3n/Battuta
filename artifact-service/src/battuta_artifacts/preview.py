"""Localhost preview of a project artifact: static files served, or a vite dev server for an app.

The detached child process is either a static file server that exits once idle, or an app supervisor that
runs `vite dev` on a free 9xxx port and stops it after a fixed lifetime.
"""

import argparse
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .config import database_path
from .deploy import CLOUDFLARE_CREDENTIAL_VARS, base_path, gateway_bindings, render_app_config, write_app_config
from .files import allowed_link_root, open_source
from .gateways import load_gateways, resource_path
from .html_insert import insert_before_body_end
from .public import RUM_TOKEN_VAR
from .registry import ArtifactError, NotFound, Registry

STATE_PATH = "/__preview/state"
APP = "app"
# The detached preview serves local files only; it must not hold the public Worker's credentials.
PUBLIC_CREDENTIALS = CLOUDFLARE_CREDENTIAL_VARS + (RUM_TOKEN_VAR,)
# The vite process also gets no Cloudflare or wrangler settings and a fresh, empty config directory (see app_env).
TOOLING_ENV_PREFIXES = ("CLOUDFLARE_", "WRANGLER_", "CF_")
# Switch for miniflare's start-up fetch of https://workers.cloudflare.com/cf.json (the Request.cf object). It is
# undocumented; read in miniflare 5.20261216.0, which the starter lockfile pins. Set for the vite process only.
CF_FETCH_SWITCH = "CLOUDFLARE_CF_FETCH_ENABLED"
IDLE_SECONDS = 1800
APP_LIFETIME_SECONDS = 1800
COMPATIBILITY_DATE = "2025-09-02"
AUXILIARY_PATH = Path(".battuta") / "auxiliary.json"
GATEWAY_DIR = Path(".battuta") / "gateways"
VITE_LOG_PATH = Path(".battuta") / "preview" / "vite.log"  # vite's stdout and stderr, kept for startup failures
POLL_MS = 1000
RELOAD_SCRIPT = f"""<script>(function () {{
  var first = null;
  setInterval(function () {{
    fetch("{STATE_PATH}", {{cache: "no-store"}}).then(function (response) {{ return response.json(); }})
      .then(function (body) {{
        if (first === null) first = body.state;
        else if (body.state !== first) location.reload();
      }}).catch(function () {{}});
  }}, {POLL_MS});
}})();</script>"""


def state_digest(item: dict) -> str:
    rows = []
    for path in sorted(item["files"]):
        try:
            info = os.stat(os.path.join(item["source_root"], path))
            rows.append((path, info.st_size, info.st_mtime_ns))
        except OSError:
            rows.append((path, "missing"))
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def free_port(start: int = 9000, end: int = 9999) -> int:
    """First loopback port in the range that can be bound right now."""
    for port in range(start, end + 1):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise ArtifactError(f"no free preview backend port between {start} and {end}")


def prepare_app_preview(item: dict) -> tuple[Path, Path]:
    """Write the dev Cloudflare config and gateway stand-ins into the working folder; returns (config, auxiliary)."""
    folder = Path(item["source_root"])
    gateways = [load_gateways()[name] for name in item["gateways"]]
    config = render_app_config(slug=item["slug"], worker_name=item["worker_name"],
                               bindings=gateway_bindings(item["gateways"]), mode="preview",
                               has_database=item["has_database"], has_storage=item["has_storage"],
                               private=not item["is_public"])
    config_path = write_app_config(folder, config)
    shutil.rmtree(folder / GATEWAY_DIR, ignore_errors=True)  # Regenerated on every launch.
    auxiliary = []
    for gateway in gateways:
        directory = folder / GATEWAY_DIR / gateway.name
        directory.mkdir(parents=True)
        shutil.copyfile(resource_path(gateway.fake), directory / "fake.ts")
        shutil.copyfile(resource_path(gateway.types), directory / "types.d.ts")  # fake.ts imports ./types.
        auxiliary.append({"config": {"name": gateway.service, "compatibilityDate": COMPATIBILITY_DATE,
                                     "entrypoint": str((directory / "fake.ts").absolute())}})
    auxiliary_path = folder / AUXILIARY_PATH
    auxiliary_path.parent.mkdir(parents=True, exist_ok=True)
    auxiliary_path.write_text(json.dumps(auxiliary, indent=2) + "\n", encoding="utf-8")
    return config_path, auxiliary_path


def app_env(config: Path, auxiliary: Path, base: str, config_home: Path) -> dict[str, str]:
    """Environment for vite: no Cloudflare credentials or settings, and config_home as its HOME and config directory.

    The Cloudflare tooling reads a saved login from $XDG_CONFIG_HOME, or from a ~/.wrangler that already exists, so
    both point at the fresh config_home: a login saved on this machine is never found. The local runtime is also told
    not to fetch Request.cf from Cloudflare; that variable is set after the filter, which would strip it.
    """
    env = {key: value for key, value in os.environ.items()
           if key not in PUBLIC_CREDENTIALS and not key.startswith(TOOLING_ENV_PREFIXES)}
    env.update(BATTUTA_CLOUDFLARE_CONFIG=str(config), BATTUTA_AUXILIARY_WORKERS=str(auxiliary),
               BATTUTA_BASE_PATH=base, CI="true", HOME=str(config_home), XDG_CONFIG_HOME=str(config_home / ".config"))
    env[CF_FETCH_SWITCH] = "false"
    return env


def start_app(folder: Path, port: int, env: dict[str, str]) -> subprocess.Popen:
    command = ["pnpm", "exec", "vite", "dev", "--host", "127.0.0.1", "--port", str(port), "--strictPort"]
    log = folder / VITE_LOG_PATH
    log.parent.mkdir(parents=True, exist_ok=True)
    # Own process group: pnpm, vite and its workers are stopped together, never left running after the preview.
    # Output goes to a log file, so a failed start (such as a gateway binding error) can be read after the fact.
    with log.open("wb") as output:
        return subprocess.Popen(command, cwd=folder, env=env, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)


def _signal_group(process, signum) -> None:
    try:
        os.killpg(process.pid, signum)
    except ProcessLookupError:
        pass


def stop_backend(process) -> None:
    """Stop the process's whole group: SIGTERM, then SIGKILL if it outlives a short wait."""
    _signal_group(process, signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _signal_group(process, signal.SIGKILL)


def supervise_app(process, lifetime: float = APP_LIFETIME_SECONDS, clock=time.monotonic, sleep=time.sleep) -> None:
    """Wait until vite exits or the lifetime passes, then stop its whole process group."""
    deadline = clock() + lifetime
    try:
        while process.poll() is None and clock() < deadline:
            sleep(0.5)
    finally:
        stop_backend(process)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        """Request logging stays off: the child's stdio is detached."""

    def do_GET(self):
        self._respond(head=False)

    def do_HEAD(self):
        self._respond(head=True)

    def _host_allowed(self):
        # A page on another host name that resolves to 127.0.0.1 must not read the working folder.
        port = self.server.server_address[1]
        if self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            return True
        self._send(403, "text/plain; charset=utf-8", b"Host is not allowed for preview\n", False)
        return False

    def _respond(self, head):
        if not self._host_allowed():
            return
        try:
            self._serve(head)
        except NotFound:
            self._send(404, "text/plain; charset=utf-8", b"artifact is no longer registered\n", head)
        except Exception:
            self._send(500, "text/plain; charset=utf-8", b"preview failed\n", head)

    def _serve(self, head):
        server = self.server
        path = unquote(urlsplit(self.path).path)
        item = server.store.project_artifact(server.project, server.artifact)
        if path == STATE_PATH:  # Polls do not count as activity.
            self._send(200, "application/json", json.dumps({"state": state_digest(item)}).encode(), head)
            return
        server.last_activity = time.monotonic()
        name = item["entry_path"] if path == "/" else path[1:]
        media = item["files"].get(name)
        if media is None:
            message = (f"{name} is not in the artifact's file list. Add it with: "
                       f"battuta-artifact build --project {server.project} --artifact {server.artifact} --file {name}")
            self._send(404, "text/plain; charset=utf-8", message.encode(), head)
            return
        try:
            with open_source(item["source_root"], name, link_root=allowed_link_root(server.project)) as stream:
                data = stream.read()
        except OSError:
            message = f"{name} is in the artifact's file list but is missing from the working folder."
            self._send(404, "text/plain; charset=utf-8", message.encode(), head)
            return
        if media == "text/html":
            html = data.decode("utf-8", errors="replace")
            data = (insert_before_body_end(html, RELOAD_SCRIPT) or html + RELOAD_SCRIPT).encode()
        self._send(200, media, data, head)

    def _send(self, status, media, body, head):
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head:
            self.wfile.write(body)


def make_server(store: Registry, project: str, artifact: str, sock: socket.socket) -> ThreadingHTTPServer:
    """Serve on an already bound and listening socket, so the port is owned before serving starts."""
    server = ThreadingHTTPServer(sock.getsockname(), _Handler, bind_and_activate=False)
    server.socket.close()
    server.socket = sock
    server.store, server.project, server.artifact = store, project, artifact
    server.last_activity = time.monotonic()
    return server


def serve_preview(server, idle_seconds=IDLE_SECONDS) -> None:
    """Serve until no page or file request has arrived for idle_seconds."""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while time.monotonic() - server.last_activity <= idle_seconds:
        time.sleep(0.1)
    server.shutdown()
    server.server_close()


def serve_app(store: Registry, project: str, artifact: str, port: int, lifetime: float = APP_LIFETIME_SECONDS) -> None:
    """Run the app's vite dev server on port until it exits or the lifetime passes."""
    item = store.project_artifact(project, artifact)
    config, auxiliary = prepare_app_preview(item)
    with tempfile.TemporaryDirectory(prefix="battuta-preview-home-") as home:  # Empty, and removed with the preview.
        (Path(home) / ".config").mkdir()
        env = app_env(config, auxiliary, base_path(item["slug"], bool(item["is_public"])), Path(home))
        supervise_app(start_app(Path(item["source_root"]), port, env), lifetime)


def _spawn(arguments: list[str], **stdio) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "battuta_artifacts.preview", *arguments], start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={name: value for name, value in os.environ.items() if name not in PUBLIC_CREDENTIALS}, **stdio)


def launch(project: str, artifact: str, port: int = 0, idle_seconds: int = IDLE_SECONDS) -> dict:
    store = Registry(database_path())
    store.check_schema()
    item = store.project_artifact(project, artifact)  # Raises NotFound before anything listens.
    if item["kind"] == APP:
        vite_port = free_port()
        child = _spawn(["--project", project, "--artifact", artifact, "--vite-port", str(vite_port)])
        url = f"http://127.0.0.1:{vite_port}{base_path(item['slug'], bool(item['is_public']))}"
        log = Path(item["source_root"]) / VITE_LOG_PATH
        return {"url": url, "pid": child.pid, "log": str(log)}
    sock = socket.create_server(("127.0.0.1", port))
    fd = sock.fileno()
    try:
        child = _spawn(["--fd", str(fd), "--project", project, "--artifact", artifact,
                        "--idle-seconds", str(idle_seconds)], pass_fds=(fd,))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    finally:
        sock.close()  # The child holds its own copy of the listening socket.
    return {"url": url, "pid": child.pid}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="battuta_artifacts.preview")
    parser.add_argument("--fd", type=int)
    parser.add_argument("--vite-port", type=int)
    parser.add_argument("--project", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--idle-seconds", type=int, default=IDLE_SECONDS)
    args = parser.parse_args()
    # `kill <pid>` must still run the cleanup in serve_app, so the vite server never outlives the preview.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    store = Registry(database_path())
    if args.vite_port is not None:
        serve_app(store, args.project, args.artifact, args.vite_port)
    else:
        serve_preview(make_server(store, args.project, args.artifact, socket.socket(fileno=args.fd)),
                      args.idle_seconds)
