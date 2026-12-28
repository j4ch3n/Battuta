"""Python side of the lock interop test: takes the specs lock through the real battuta_project.specs_lock.

  hold <specs> [seconds]           print READY once held; release after <seconds>, or on stdin EOF/line when omitted
  wait <specs> <go_ms> <id> <log> <hold_ms> <wait_s>
                                   take the lock at wall-clock <go_ms>, log enter/exit/refused lines, hold <hold_ms>
"""

from pathlib import Path
import os
import select
import signal
import sys
import time

import click

from battuta_project.specs_lock import specs_lock


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def hold(specs: Path, seconds: float | None) -> None:
    signal.alarm(120)  # a leaked helper must not outlive the test run
    with specs_lock(specs):
        print(f"READY {now_ms()}", flush=True)
        if seconds is None:
            select.select([sys.stdin], [], [], 100)
        else:
            time.sleep(seconds)
        print(f"RELEASING {now_ms()}", flush=True)


def log(path: str, line: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    try:
        os.write(fd, (line + "\n").encode())
    finally:
        os.close(fd)


def wait(specs: Path, go_ms: int, ident: str, path: str, hold_ms: int, wait_s: float) -> None:
    signal.alarm(120)
    print("READY", flush=True)
    while now_ms() < go_ms:
        time.sleep(0.0002)
    try:
        with specs_lock(specs, wait=wait_s):
            log(path, f"enter {ident} {now_ms()}")
            time.sleep(hold_ms / 1000)
            log(path, f"exit {ident} {now_ms()}")
    except click.ClickException as error:
        log(path, f"refused {ident} {now_ms()} {error.message}")


if __name__ == "__main__":
    command, specs, *rest = sys.argv[1:]
    if command == "hold":
        hold(Path(specs), float(rest[0]) if rest else None)
    else:
        go, ident, path, hold_ms, wait_s = rest
        wait(Path(specs), int(go), ident, path, int(hold_ms), float(wait_s))
