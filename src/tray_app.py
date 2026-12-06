"""System tray controller, input orchestrator, and async appraisal dispatcher."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import subprocess
import sys
import threading

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from assets.icon import create_tray_qicon
from src import __app_name__, __version__
from src.config_manager import ConfigManager
from src.gamepad_listener import GamepadListener
from src.gemini_judge import AppraisalCardData, GeminiJudge
from src.hotkey_listener import GlobalHotkeyListener
from src.overlay_window import ClownRadarOverlay
from src.paths import get_log_path
from src.screen_capture import RawScreenShot, encode_raw_screenshot, grab_raw_screen

logger = logging.getLogger(__name__)


def open_external_file(path: Path) -> None:
    """Open a local text/config/log file in the OS default editor."""
    if not path.exists():
        path.touch()
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
            return
        subprocess.Popen(["xdg-open", str(path)])
    except Exception as exc:
        logger.warning("Native file opener failed for %s (%s); trying QDesktopServices.", path, exc)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class ClownRadarController(QObject):
    """Coordinates tray icon, hotkey/gamepad listeners, screen capture, Gemini API, and overlay UI."""

    trigger_signal = Signal(str)
    escape_signal = Signal()
    appraisal_ready_signal = Signal(int, object)

    def __init__(self, app: QApplication, config_mgr: ConfigManager) -> None:
        super().__init__()
        self._app = app
        self._config_mgr = config_mgr
        self._judge = GeminiJudge()
        self._session_id: int = 0

        cfg = self._config_mgr.config
        self._overlay = ClownRadarOverlay(
            overlay_position=cfg.overlay_position,
            overlay_width=cfg.overlay_width,
            display_seconds=cfg.display_seconds,
        )

        # Connect cross-thread signals onto Qt main GUI thread
        self.trigger_signal.connect(self._on_trigger_main_thread)
        self.escape_signal.connect(self._on_escape_main_thread)
        self.appraisal_ready_signal.connect(self._on_appraisal_ready)

        # Build system tray icon & context menu
        self._tray = QSystemTrayIcon(create_tray_qicon(), self)
        self._tray.setToolTip(f"{__app_name__} v{__version__}")
        self._build_tray_menu()
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

        # Global keyboard listener (background thread -> emits Qt signals)
        self._hotkey_listener = GlobalHotkeyListener(
            hotkey_spec=cfg.hotkey_keyboard,
            on_trigger=lambda src: self.trigger_signal.emit(src),
            on_escape=lambda: self.escape_signal.emit(),
        )

        # SDL2 background gamepad listener (pumped at ~60Hz on main thread)
        self._gamepad_listener = GamepadListener(
            on_trigger=lambda src: self.trigger_signal.emit(src),
            combo_enabled=cfg.gamepad_combo_enabled,
            touchpad_long_press_sec=cfg.gamepad_touchpad_long_press_sec,
        )
        self._gamepad_timer = QTimer(self)
        self._gamepad_timer.setInterval(16)  # ~60Hz
        self._gamepad_timer.timeout.connect(self._gamepad_listener.poll)

    def start(self) -> None:
        """Start keyboard & gamepad listeners and display brief startup status."""
        self._hotkey_listener.start()
        self._gamepad_listener.start()
        self._gamepad_timer.start()

        cfg = self._config_mgr.config
        hk_upper = cfg.hotkey_keyboard.upper()
        if not cfg.has_valid_api_key:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 8.0)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="STASH",
                    item_name=f"{__app_name__} 已启动（待填 API Key）",
                    one_liner="先去右下角托盘填入 Gemini API Key 就能愉快鉴宝啦！",
                    bullets=[
                        "右键右下角托盘图标 -> 点击「打开配置文件 (config.json)」",
                        "填入 api_key 保存后，点击托盘菜单「重新加载配置」即可生效",
                        f"支持热键 {hk_upper} / 手柄 L3+R3 同按 / PS 触摸板长按 {cfg.gamepad_touchpad_long_press_sec:.1f}s",
                    ],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds)
        else:
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, 4.0)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="KEEP",
                    item_name=f"{__app_name__} 后台待命中",
                    one_liner="凯恩之眼已上线，对准装备按键即可 3 秒毒舌鉴宝！",
                    bullets=[
                        f"键盘触发：{hk_upper}（卡片显示时按 Esc 立即收起）",
                        f"手柄触发：L3+R3 同时下压，或 PS 触摸板长按 {cfg.gamepad_touchpad_long_press_sec:.1f} 秒",
                        f"当前模型：{cfg.model}（右下角托盘可随时改配置与规则）",
                    ],
                )
            )
            self._overlay.update_preferences(cfg.overlay_position, cfg.overlay_width, cfg.display_seconds)

        logger.info("%s v%s started and standing by in system tray.", __app_name__, __version__)

    def shutdown(self) -> None:
        """Cleanly stop timers, input hooks, and tray icon before quitting."""
        logger.info("Shutting down %s...", __app_name__)
        self._session_id += 1
        self._gamepad_timer.stop()
        self._hotkey_listener.stop()
        self._gamepad_listener.stop()
        self._overlay.dismiss_immediately()
        self._tray.hide()
        self._app.quit()

    def _build_tray_menu(self) -> None:
        menu = QMenu()
        hk_label = self._config_mgr.config.hotkey_keyboard.upper()

        self._act_capture = QAction(f"立即截屏鉴宝 ({hk_label})", menu)
        # Delay 180ms when clicked from menu so the context menu itself closes before grabbing screen
        self._act_capture.triggered.connect(
            lambda: QTimer.singleShot(180, lambda: self.trigger_signal.emit("tray_menu"))
        )
        menu.addAction(self._act_capture)

        menu.addSeparator()

        act_open_cfg = QAction("打开配置文件 (config.json)", menu)
        act_open_cfg.triggered.connect(lambda: open_external_file(self._config_mgr.config_path))
        menu.addAction(act_open_cfg)

        act_open_rules = QAction("打开鉴宝规则 (rules.md)", menu)
        act_open_rules.triggered.connect(lambda: open_external_file(self._config_mgr.rules_path))
        menu.addAction(act_open_rules)

        act_reload = QAction("重新加载配置", menu)
        act_reload.triggered.connect(self._reload_configuration)
        menu.addAction(act_reload)

        act_open_log = QAction("查看运行日志 (app.log)", menu)
        act_open_log.triggered.connect(lambda: open_external_file(get_log_path(self._config_mgr.base_dir)))
        menu.addAction(act_open_log)

        menu.addSeparator()

        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self.shutdown)
        menu.addAction(act_quit)

        self._tray.setContextMenu(menu)
        self._menu = menu

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            open_external_file(self._config_mgr.config_path)

    def _reload_configuration(self) -> None:
        try:
            cfg, _ = self._config_mgr.load()
            self._act_capture.setText(f"立即截屏鉴宝 ({cfg.hotkey_keyboard.upper()})")
            self._hotkey_listener.update_hotkey(cfg.hotkey_keyboard)
            self._gamepad_listener.update_config(
                combo_enabled=cfg.gamepad_combo_enabled,
                touchpad_long_press_sec=cfg.gamepad_touchpad_long_press_sec,
            )
            self._overlay.update_preferences(
                overlay_position=cfg.overlay_position,
                overlay_width=cfg.overlay_width,
                display_seconds=4.5,
            )
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="KEEP",
                    item_name="配置热重载成功",
                    one_liner="最新的 config.json 与 rules.md 已即时生效！",
                    bullets=[
                        f"模型：{cfg.model} | API Key：{'已配置' if cfg.has_valid_api_key else '未配置'}",
                        f"热键：{cfg.hotkey_keyboard.upper()} | 停留：{cfg.display_seconds:.0f}s | 位置：{cfg.overlay_position}",
                        f"手柄组合键：{'开启' if cfg.gamepad_combo_enabled else '关闭'} | 触摸板长按：{cfg.gamepad_touchpad_long_press_sec:.1f}s",
                    ],
                )
            )
            self._overlay.update_preferences(
                overlay_position=cfg.overlay_position,
                overlay_width=cfg.overlay_width,
                display_seconds=cfg.display_seconds,
            )
        except Exception as exc:
            logger.error("Hot-reload failed: %s", exc)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="CLOWN",
                    item_name="配置文件格式有误",
                    one_liner="config.json 语法写劈叉了，检查下是不是少了逗号或引号！",
                    bullets=[
                        f"解析报错：{exc}",
                        "已保留上一次正常配置继续运行",
                        "修复 config.json 保存后再次点击「重新加载配置」即可",
                    ],
                )
            )

    def _on_escape_main_thread(self) -> None:
        """Immediately hide card (and cancel any in-flight appraisal) ONLY if overlay is active."""
        if self._overlay.is_card_active:
            logger.info("Esc pressed while overlay active -> dismissing card immediately.")
            self._session_id += 1  # Invalidate any in-flight request
            self._overlay.dismiss_immediately()

    def _on_trigger_main_thread(self, source: str) -> None:
        """Capture clean screen (~10ms), pop instant `🔍 正在鉴宝...` strip (<50ms), and spawn AI worker."""
        self._session_id += 1
        req_id = self._session_id
        logger.info("Appraisal session #%d triggered by [%s]", req_id, source)

        # Hide any previously displayed card before grabbing pixels (belt-and-suspenders alongside WDA_EXCLUDEFROMCAPTURE)
        if self._overlay.isVisible():
            self._overlay.dismiss_immediately()
            QApplication.processEvents()

        try:
            raw_shot = grab_raw_screen()
        except Exception as exc:
            logger.exception("Screen capture failed on session #%d: %s", req_id, exc)
            self._overlay.show_appraisal(
                AppraisalCardData(
                    verdict="CLOWN",
                    item_name="截屏失败",
                    one_liner="没抓到游戏画面，请检查屏幕权限或无边框窗口模式！",
                    bullets=[
                        f"底层报错：{exc}",
                        "建议在暗黑2视频设置中使用「无边框窗口化」或「窗口化」模式",
                    ],
                )
            )
            return

        # Stage 1 (<50ms): Show instant corner mini strip
        cfg = self._config_mgr.config
        self._overlay.update_preferences(
            overlay_position=cfg.overlay_position,
            overlay_width=cfg.overlay_width,
            display_seconds=cfg.display_seconds,
        )
        self._overlay.show_scanning(region=raw_shot.region, source=raw_shot.source)

        system_instruction = self._config_mgr.build_system_instruction()
        worker = threading.Thread(
            target=self._run_appraisal_worker,
            args=(req_id, raw_shot, cfg, system_instruction),
            name=f"gemini-req-{req_id}",
            daemon=True,
        )
        worker.start()

    def _run_appraisal_worker(
        self,
        req_id: int,
        raw_shot: RawScreenShot,
        cfg,
        system_instruction: str,
    ) -> None:
        try:
            payload = encode_raw_screenshot(raw_shot)
            result = self._judge.appraise_screenshot(
                jpeg_bytes=payload.jpeg_bytes,
                config=cfg,
                system_instruction=system_instruction,
            )
        except Exception as exc:
            logger.exception("Unexpected worker error on session #%d: %s", req_id, exc)
            result = AppraisalCardData(
                verdict="CLOWN",
                item_name="鉴宝内部异常",
                one_liner="后台处理出了点岔子，详情已写入 app.log。",
                bullets=[str(exc)[:120], "可右键托盘查看 app.log 排查具体原因"],
            )

        self.appraisal_ready_signal.emit(req_id, result)

    def _on_appraisal_ready(self, req_id: int, result: object) -> None:
        if req_id != self._session_id:
            logger.debug("Discarding superseded/cancelled appraisal session #%d (current=#%d)", req_id, self._session_id)
            return
        if isinstance(result, AppraisalCardData):
            self._overlay.show_appraisal(result)
