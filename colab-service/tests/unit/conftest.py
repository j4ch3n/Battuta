"""Fake `colab` binary on PATH: records argv and emulates run, sessions, status and stop."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

FAKE_COLAB = f"""#!{sys.executable}
import json, os, sys, time
args = sys.argv[1:]
with open(os.environ["FAKE_COLAB_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
cmd = args[0] if args else ""
if cmd in ("run", "exec"):
    time.sleep(float(os.environ.get("FAKE_RUN_SLEEP", "0")))
    if "--smoke" in args or cmd == "exec":
        print("BATTUTA_SMOKE_PASS")
    print("training step")
    sys.exit(int(os.environ.get("FAKE_RUN_EXIT", "0")))
if cmd == "sessions":
    print(open(os.environ["FAKE_SESSIONS"]).read(), end="")
elif cmd == "status":
    print(open(os.environ["FAKE_STATUS"]).read(), end="")
elif cmd == "stop":
    sys.exit(int(os.environ.get("FAKE_STOP_EXIT", "0")))
"""


@dataclass
class FakeColab:
    root: Path
    log: Path
    sessions: Path
    status: Path

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def set_sessions(self, rows: list[tuple[str, str, str]]) -> None:
        """rows are (name, hardware, state) and feed both `sessions` and `status`."""
        listing = "".join(
            f"[{name}] m-s-{name} | Hardware: {hw} | Shape: Standard | Variant: DEFAULT\n"
            for name, hw, _ in rows
        )
        status = "".join(
            f"[{name}] m-s-{name} | Hardware: {hw} | Shape: Standard | Variant: DEFAULT"
            f" | Status: {state}\n"
            for name, hw, state in rows
        )
        self.sessions.write_text(listing)
        self.status.write_text(status)


@pytest.fixture
def fake_colab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeColab:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "colab"
    stub.write_text(FAKE_COLAB)
    stub.chmod(0o755)
    fake = FakeColab(
        root=tmp_path / "state",
        log=tmp_path / "colab-calls.log",
        sessions=tmp_path / "sessions.txt",
        status=tmp_path / "status.txt",
    )
    fake.set_sessions([])
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_COLAB_LOG", str(fake.log))
    monkeypatch.setenv("FAKE_SESSIONS", str(fake.sessions))
    monkeypatch.setenv("FAKE_STATUS", str(fake.status))
    monkeypatch.setenv("BATTUTA_ML_STATE_DIR", str(fake.root))
    return fake
