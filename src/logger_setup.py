"""Real-time file logging for PyInstaller `--windowed` troubleshooting."""

from __future__ import annotations

import io
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import threading
from types import TracebackType

from src.paths import get_log_path


class FlushingRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler that flushes to disk immediately on every log record."""

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        self.flush()


def _guard_windowed_stdio() -> None:
    """Ensure sys.stdout / sys.stderr are valid streams under PyInstaller `--windowed` on Windows."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115


def setup_logging(base_dir: Path | None = None, level: int = logging.INFO) -> Path:
    """Configure root logger to write real-time UTF-8 logs into `app.log`."""
    _guard_windowed_stdio()
    log_path = get_log_path(base_dir)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Avoid duplicate handlers if called multiple times (e.g., during tests).
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)-7s | %(threadName)-14s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = FlushingRotatingFileHandler(
        filename=str(log_path),
        maxBytes=2 * 1024 * 1024,  # 2 MB per file
        backupCount=2,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    # Attach console handler when running from terminal (non-windowed dev mode).
    if isinstance(sys.stderr, io.TextIOBase) and getattr(sys.stderr, "name", "") != os.devnull:
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setFormatter(formatter)
        root_logger.addHandler(console_handler)

    # Reduce verbose HTTP wire logs from httpx / httpcore / urllib3 so API keys/headers never leak.
    for noisy_logger in ("httpx", "httpx2", "httpcore", "httpcore2", "urllib3", "PIL"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    def _handle_uncaught_exception(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_traceback: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logging.getLogger("uncaught").critical(
            "Uncaught main-thread exception",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    def _handle_thread_exception(args: threading.ExceptHookArgs) -> None:
        logging.getLogger("uncaught.thread").critical(
            "Uncaught exception in thread '%s'",
            args.thread.name if args.thread else "unknown",
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = _handle_uncaught_exception
    threading.excepthook = _handle_thread_exception

    return log_path
