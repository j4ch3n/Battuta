"""Runs inside the no-network sandbox of test_preview_isolation.py; not a test module.

Starts the app preview, waits until it is ready, then uploads, lists, reads and deletes a file through the app's own
file API. Prints one JSON line. Mode "real" starts the preview with the product's own launch(); mode "control" runs
the same preview code with the CF_FETCH switch removed from the vite environment (the only difference).
"""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from battuta_artifacts import preview
from battuta_artifacts.config import database_path
from battuta_artifacts.deploy import base_path
from battuta_artifacts.registry import Registry

READY_SECONDS = 240
CONTROL_SNIPPET = """
import signal, sys
from battuta_artifacts import preview
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # As in preview's own main: SIGTERM still stops vite.
original = preview.app_env
def without_switch(*args):
    env = original(*args)
    env.pop(preview.CF_FETCH_SWITCH)
    return env
preview.app_env = without_switch
store = preview.Registry(preview.database_path())
preview.serve_app(store, sys.argv[1], sys.argv[2], int(sys.argv[3]))
"""


def call(method, url, body=None, headers=None):
    request = Request(url, data=body, method=method, headers=headers or {})
    try:
        with urlopen(request, timeout=20) as response:
            return response.status, response.read()
    except HTTPError as error:
        return error.code, error.read()


def start(project, artifact, mode):
    if mode == "real":
        launched = preview.launch(project, artifact)
        return launched["url"], launched["pid"]
    port = preview.free_port()
    item = Registry(database_path()).project_artifact(project, artifact)
    child = subprocess.Popen([sys.executable, "-c", CONTROL_SNIPPET, project, artifact, str(port)],
                             start_new_session=True, stdin=subprocess.DEVNULL)
    return f"http://127.0.0.1:{port}{base_path(item['slug'], bool(item['is_public']))}", child.pid


def wait_ready(url):
    deadline = time.monotonic() + READY_SECONDS
    while time.monotonic() < deadline:
        try:
            if call("GET", url)[0] == 200:
                return True
        except (URLError, OSError):
            pass
        time.sleep(1)
    return False


def file_cycle(url):
    key, data = "isolation.txt", b"hello local r2"
    put = call("PUT", f"{url}files/{key}", data, {"Sec-Fetch-Site": "same-origin", "Content-Type": "text/plain",
                                                  "Content-Length": str(len(data))})
    listed = json.loads(call("GET", f"{url}files")[1])["files"]
    read = call("GET", f"{url}files/{key}")
    delete = call("DELETE", f"{url}files/{key}", None, {"Sec-Fetch-Site": "same-origin"})
    after = json.loads(call("GET", f"{url}files")[1])["files"]
    gone = call("GET", f"{url}files/{key}")[0]
    return {"put": put[0], "listed": [f["key"] for f in listed], "read": [read[0], read[1].decode()],
            "delete": delete[0], "listed_after": [f["key"] for f in after], "read_after_delete": gone}


def main():
    project, artifact, mode = sys.argv[1:4]
    result = {"mode": mode, "started": datetime.now(timezone.utc).isoformat(), "ready": False, "cycle": None}
    url, pid = start(project, artifact, mode)
    try:
        result["ready"] = wait_ready(url)
        if result["ready"]:
            result["cycle"] = file_cycle(url)
    finally:
        try:
            os.killpg(pid, signal.SIGTERM)  # The preview child leads its own session; it stops vite on SIGTERM.
        except ProcessLookupError:
            pass
        time.sleep(3)
    print("RESULT " + json.dumps(result))


main()
