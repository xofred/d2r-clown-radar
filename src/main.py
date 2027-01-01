"""Entrypoint for D2R ClownRadar (`python -m src.main` or `D2R-ClownRadar.exe`)."""

from __future__ import annotations

# CRITICAL: Configure SDL2 background joystick & PS4/PS5 HIDAPI env vars BEFORE importing pygame!
import src.bootstrap_env  # noqa: F401

import json
import logging
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from src import __app_name__, __version__
from src.config_manager import ConfigManager
from src.logger_setup import setup_logging
from src.paths import get_app_dir
from src.tray_app import ClownRadarController

SINGLE_INSTANCE_KEY = "D2RClownRadar_SingleInstance_v1"


def _acquire_single_instance() -> QLocalServer | None:
    """Prevent accidental duplicate background instances when double-clicking `.exe`."""
    probe = QLocalSocket()
    probe.connectToServer(SINGLE_INSTANCE_KEY)
    if probe.waitForConnected(150):
        probe.disconnectFromServer()
        return None

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    server = QLocalServer()
    if not server.listen(SINGLE_INSTANCE_KEY):
        # Even if local socket creation fails for permissions reasons, don't block startup
        return server
    return server


def main() -> int:
    app_dir = get_app_dir()
    log_path = setup_logging(app_dir)
    logger = logging.getLogger("main")
    logger.info("============================================================")
    logger.info("Starting %s v%s (platform=%s, python=%s)", __app_name__, __version__, sys.platform, sys.version.split()[0])
    logger.info("Working directory / external config dir: %s", app_dir)
    logger.info("Log file: %s", log_path)

    # Enable crisp fractional High-DPI scaling before creating QApplication
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setApplicationVersion(__version__)
    # Crucial: hiding the temporary overlay card must NOT quit the tray background app!
    app.setQuitOnLastWindowClosed(False)

    instance_server = _acquire_single_instance()
    if instance_server is None:
        logger.warning("Another instance of %s is already running; exiting duplicate process.", __app_name__)
        return 0

    config_mgr = ConfigManager(app_dir)
    try:
        config_mgr.load()
    except json.JSONDecodeError as exc:
        logger.warning("Initial config.json has invalid JSON syntax (%s); using fallback configuration.", exc)
    except Exception:
        logger.exception("Unexpected internal error during initial config load; using fallback configuration.")

    controller = ClownRadarController(app=app, config_mgr=config_mgr)
    app.aboutToQuit.connect(controller.shutdown)
    controller.start()

    if "--smoke-test" in sys.argv:
        logger.info("Smoke-test mode active; scheduling clean shutdown in 800ms.")
        QTimer.singleShot(800, controller.shutdown)

    try:
        exit_code = app.exec()
    finally:
        controller.shutdown()
        instance_server.close()
    logger.info("%s exited cleanly with code %d.", __app_name__, exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
