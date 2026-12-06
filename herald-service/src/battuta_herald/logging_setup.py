"""Daily-rotated UTC logging setup for Herald daemon and plugins."""

from __future__ import annotations

import logging
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from battuta_herald.config import PLUGIN_ID_PATTERN, HeraldError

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


def configure_daemon_logger(plugins_dir: Path) -> logging.Logger:
    """Configure and return the daily-rotated daemon logger under `<plugins_dir>/_logs/herald.log`."""
    return _configure_rotating_file_logger("battuta_herald.daemon", plugins_dir / "_logs" / "herald.log")


def get_plugin_logger(plugins_dir: Path, plugin_id: str) -> logging.Logger:
    """Configure and return the daily-rotated logger under `<plugins_dir>/<plugin_id>/logs/plugin.log`."""
    if not PLUGIN_ID_PATTERN.fullmatch(plugin_id):
        raise HeraldError("invalid_plugin_id", f"Invalid plugin_id: {plugin_id!r}")
    return _configure_rotating_file_logger(
        f"battuta_herald.plugin.{plugin_id}",
        plugins_dir / plugin_id / "logs" / "plugin.log",
    )
