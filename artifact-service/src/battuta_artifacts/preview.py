"""Localhost preview of a project artifact's working files, detached and exiting once idle."""

import argparse
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .config import database_path
from .deploy import ACCESS_AUD_VAR, ACCESS_TEAM_DOMAIN_VAR, Binding, load_author_config, render_config, write_config
from .files import allowed_link_root, open_source
from .gateways import load_gateways, resource_path
from .html_insert import insert_before_body_end
from .registry import ArtifactError, NotFound, Registry

STATE_PATH = "/__preview/state"
API_PREFIX = "/api/"
PRIVATE_APP = "private-app"
# The detached preview serves local files only; it must not hold the public Worker's credentials.
PUBLIC_CREDENTIALS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN")
# Access settings belong to the deployed Worker; the local backend must not see them either.
ACCESS_VARS = (ACCESS_TEAM_DOMAIN_VAR, ACCESS_AUD_VAR)
HOP_BY_HOP = ("connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
              "transfer-encoding", "upgrade")
PREVIEW_DIR = ".battuta-preview"
BACKEND_TIMEOUT_SECONDS = 30
IDLE_SECONDS = 1800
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


def prepare_app_preview(item: dict) -> list[Path]:
    """Write the preview Wrangler configs into the working api/ folder; returns them, app config first."""
    api = Path(item["source_root"]) / "api"
    author = load_author_config(api / "wrangler.jsonc")
    gateways = [load_gateways()[name] for name in item["gateways"]]
    config = render_config(author, slug=item["slug"], worker_name=item["worker_name"],
                           bindings=[Binding(g.binding, g.service) for g in gateways], mode="preview")
    configs = [write_config(api, config)]
    for gateway in gateways:
        directory = api / PREVIEW_DIR / gateway.name
        shutil.rmtree(directory, ignore_errors=True)  # Regenerated on every launch.
        directory.mkdir(parents=True)
        shutil.copyfile(resource_path(gateway.fake), directory / "fake.ts")
        shutil.copyfile(resource_path(gateway.types), directory / "types.d.ts")  # fake.ts imports ./types.
        gateway_config = {"name": gateway.service, "main": "fake.ts",
                          "compatibility_date": author["compatibility_date"]}
        configs.append(directory / "wrangler.jsonc")
        configs[-1].write_text(json.dumps(gateway_config, indent=2) + "\n", encoding="utf-8")
    return configs


def backend_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in PUBLIC_CREDENTIALS + ACCESS_VARS}
    env["WRANGLER_SEND_METRICS"] = "false"
    return env


def start_backend(api: Path, configs: list[Path], port: int, env: dict[str, str]) -> subprocess.Popen:
    command = ["pnpm", "exec", "wrangler", "dev"]
    for config in configs:
        command += ["-c", str(config)]
    command += ["--ip", "127.0.0.1", "--port", str(port)]
    # Own process group: pnpm, wrangler and workerd are stopped together, never left running after the preview.
    return subprocess.Popen(command, cwd=api, env=env, start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _signal_group(process, signum) -> None:
    try:
        os.killpg(process.pid, signum)
    except ProcessLookupError:
        pass


def stop_backend(process) -> None:
    """Stop the backend's whole process group: SIGTERM, then SIGKILL if it outlives a short wait."""
    _signal_group(process, signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _signal_group(process, signal.SIGKILL)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        """Request logging stays off: the child's stdio is detached."""

    def do_GET(self):
        self._respond(head=False)

    def do_HEAD(self):
        self._respond(head=True)

    def do_POST(self):
        self._write()

    def do_PUT(self):
        self._write()

    def do_PATCH(self):
        self._write()

    def do_DELETE(self):
        self._write()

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

    def _write(self):
        if self.server.backend_port is None:  # Static previews stay read-only: the stock refusal.
            self.send_error(501)
            return
        if not self._host_allowed():
            return
        if not urlsplit(self.path).path.startswith(API_PREFIX):
            self._send(405, "text/plain; charset=utf-8", b"only /api/ accepts this method in preview\n", False)
            return
        self._proxy(head=False)

    def _proxy(self, head):
        """Forward a backend request unchanged apart from Host and hop-by-hop headers."""
        self.server.last_activity = time.monotonic()
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {name: value for name, value in self.headers.items()
                   if name.lower() not in HOP_BY_HOP + ("host", "accept-encoding")}  # Responses are sent unencoded.
        connection = http.client.HTTPConnection("127.0.0.1", self.server.backend_port, timeout=BACKEND_TIMEOUT_SECONDS)
        try:
            connection.request(self.command, self.path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            media = response.getheader("Content-Type", "application/octet-stream")
            status = response.status
        except (OSError, http.client.HTTPException):
            self._send(502, "text/plain; charset=utf-8", b"backend is not running\n", head)
            return
        finally:
            connection.close()
        self._send(status, media, data, head)

    def _serve(self, head):
        server = self.server
        path = unquote(urlsplit(self.path).path)
        item = server.store.project_artifact(server.project, server.artifact)
        if path == STATE_PATH:  # Polls do not count as activity.
            self._send(200, "application/json", json.dumps({"state": state_digest(item)}).encode(), head)
            return
        server.last_activity = time.monotonic()
        if server.backend_port is not None and urlsplit(self.path).path.startswith(API_PREFIX):
            self._proxy(head)
            return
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


def make_server(store: Registry, project: str, artifact: str, sock: socket.socket,
                backend_port: int | None = None) -> ThreadingHTTPServer:
    """Serve on an already bound and listening socket, so the port is owned before serving starts."""
    server = ThreadingHTTPServer(sock.getsockname(), _Handler, bind_and_activate=False)
    server.socket.close()
    server.socket = sock
    server.store, server.project, server.artifact = store, project, artifact
    server.backend_port = backend_port  # None for static artifacts: /api/ paths are plain files there.
    server.last_activity = time.monotonic()
    return server


def serve_preview(server, idle_seconds=IDLE_SECONDS) -> None:
    """Serve until no page or file request has arrived for idle_seconds."""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    while time.monotonic() - server.last_activity <= idle_seconds:
        time.sleep(0.1)
    server.shutdown()
    server.server_close()


def serve_with_backend(store: Registry, project: str, artifact: str, sock: socket.socket,
                       idle_seconds: int = IDLE_SECONDS) -> None:
    """Serve the artifact; a private app also gets its wrangler dev backend, stopped when serving ends."""
    item = store.project_artifact(project, artifact)
    if item["kind"] != PRIVATE_APP:
        serve_preview(make_server(store, project, artifact, sock), idle_seconds)
        return
    configs = prepare_app_preview(item)
    port = free_port()
    backend = start_backend(Path(item["source_root"]) / "api", configs, port, backend_env())
    try:
        serve_preview(make_server(store, project, artifact, sock, backend_port=port), idle_seconds)
    finally:
        stop_backend(backend)


def launch(project: str, artifact: str, port: int = 0, idle_seconds: int = IDLE_SECONDS) -> dict:
    store = Registry(database_path())
    store.check_schema()
    item = store.project_artifact(project, artifact)  # Raises NotFound before anything listens.
    sock = socket.create_server(("127.0.0.1", port))
    fd = sock.fileno()
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "battuta_artifacts.preview", "--fd", str(fd), "--project", project,
             "--artifact", artifact, "--idle-seconds", str(idle_seconds)],
            pass_fds=(fd,), start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={name: value for name, value in os.environ.items() if name not in PUBLIC_CREDENTIALS + ACCESS_VARS})
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    finally:
        sock.close()  # The child holds its own copy of the listening socket.
    result = {"url": url, "pid": child.pid}
    if item["kind"] == PRIVATE_APP:
        result["api_url"] = f"{url}api/"
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="battuta_artifacts.preview")
    parser.add_argument("--fd", type=int, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--idle-seconds", type=int, default=IDLE_SECONDS)
    args = parser.parse_args()
    # `kill <pid>` must still run serve_with_backend's cleanup, so the backend never outlives the preview.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    serve_with_backend(Registry(database_path()), args.project, args.artifact, socket.socket(fileno=args.fd),
                       args.idle_seconds)
