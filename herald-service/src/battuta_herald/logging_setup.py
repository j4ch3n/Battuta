"""Daily-rotated UTC logging setup for Herald daemon and drills."""

from __future__ import annotations

import logging
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from battuta_herald.config import DRILL_ID_PATTERN, HeraldError, default_herald_dir

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
RETENTION_DAYS = 30


def _configure_rotating_file_logger(logger_name: str, log_path: Path) -> logging.Logger:
    resolved_path = log_path.resolve()
    resolved_path.parent.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    target = str(resolved_path)
    existing_rotating = [h for h in logger.handlers if isinstance(h, TimedRotatingFileHandler)]
    if len(existing_rotating) == 1 and existing_rotating[0].baseFilename == target:
        return logger

    for handler in existing_rotating:
        logger.removeHandler(handler)
        handler.close()

    handler = TimedRotatingFileHandler(
        target,
        when="midnight",
        interval=1,
        backupCount=RETENTION_DAYS,
        encoding="utf-8",
        utc=True,
    )
    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
    formatter.converter = time.gmtime
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger


def configure_daemon_logger(drills_dir: Path) -> logging.Logger:
    """Keep custom drill workspaces self-contained."""
    root = default_herald_dir()
    logs = root / "logs" if drills_dir == root / "drills" else drills_dir / "_logs"
    return _configure_rotating_file_logger("battuta_herald.daemon", logs / "herald.log")


def get_drill_logger(drills_dir: Path, drill_id: str) -> logging.Logger:
    """Configure and return the daily-rotated logger under `<drills_dir>/<drill_id>/logs/drill.log`."""
    if not DRILL_ID_PATTERN.fullmatch(drill_id):
        raise HeraldError("invalid_drill_id", f"Invalid drill_id: {drill_id!r}")
    return _configure_rotating_file_logger(
        f"battuta_herald.drill.{drill_id}",
        drills_dir / drill_id / "logs" / "drill.log",
    )
