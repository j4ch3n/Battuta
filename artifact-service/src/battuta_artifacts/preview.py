"""Localhost preview of a project artifact's working files, detached and exiting once idle."""

import argparse
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from .config import database_path
from .files import allowed_link_root, open_source
from .html_insert import insert_before_body_end
from .registry import NotFound, Registry

STATE_PATH = "/__preview/state"
# The detached preview serves local files only; it must not hold the public Worker's credentials.
PUBLIC_CREDENTIALS = ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID", "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN")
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


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        """Request logging stays off: the child's stdio is detached."""

    def do_GET(self):
        self._respond(head=False)

    def do_HEAD(self):
        self._respond(head=True)

    def _respond(self, head):
        # A page on another host name that resolves to 127.0.0.1 must not read the working folder.
        port = self.server.server_address[1]
        if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
            self._send(403, "text/plain; charset=utf-8", b"Host is not allowed for preview\n", head)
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


def launch(project: str, artifact: str, port: int = 0, idle_seconds: int = IDLE_SECONDS) -> dict:
    store = Registry(database_path())
    store.check_schema()
    store.project_artifact(project, artifact)  # Raises NotFound before anything listens.
    sock = socket.create_server(("127.0.0.1", port))
    fd = sock.fileno()
    try:
        child = subprocess.Popen(
            [sys.executable, "-m", "battuta_artifacts.preview", "--fd", str(fd), "--project", project,
             "--artifact", artifact, "--idle-seconds", str(idle_seconds)],
            pass_fds=(fd,), start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={name: value for name, value in os.environ.items() if name not in PUBLIC_CREDENTIALS})
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/"
    finally:
        sock.close()  # The child holds its own copy of the listening socket.
    return {"url": url, "pid": child.pid}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(prog="battuta_artifacts.preview")
    parser.add_argument("--fd", type=int, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--idle-seconds", type=int, default=IDLE_SECONDS)
    args = parser.parse_args()
    server = make_server(Registry(database_path()), args.project, args.artifact, socket.socket(fileno=args.fd))
    serve_preview(server, args.idle_seconds)
