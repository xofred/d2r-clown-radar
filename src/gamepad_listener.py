"""Background gamepad listener (`pygame` + `pygame._sdl2.controller`).

Supports simultaneous dual-insurance triggers without conflict:
1. Universal mode (Xbox / Steam / DS4Windows / native PS): `L3 + R3` pressed within
   200ms tolerance, with 1.5s anti-mispress cooldown.
2. Native PlayStation mode (DualShock 4 / DualSense): Long-press `Touchpad` button
   for `0.6s` (configurable via `gamepad_touchpad_long_press_sec`).
3. Hotplug auto-detection & reconnection when controllers connect/disconnect mid-game.
"""

from __future__ import annotations

# CRITICAL: Must execute before `import pygame`!
import src.bootstrap_env  # noqa: F401

from collections.abc import Callable
from dataclasses import dataclass
import logging
import time

import pygame
from pygame._sdl2 import controller as sdl_controller

logger = logging.getLogger(__name__)

# Standardized SDL2 GameController button IDs
BTN_BACK: int = getattr(pygame, "CONTROLLER_BUTTON_BACK", 4)  # Select / View / Share / Create
BTN_LEFTSTICK: int = getattr(pygame, "CONTROLLER_BUTTON_LEFTSTICK", 7)
BTN_RIGHTSTICK: int = getattr(pygame, "CONTROLLER_BUTTON_RIGHTSTICK", 8)
# SDL 2.0.14+ defines SDL_CONTROLLER_BUTTON_TOUCHPAD = 20 (pygame 2.6 exposes MAX=21)
BTN_TOUCHPAD: int = getattr(pygame, "CONTROLLER_BUTTON_TOUCHPAD", 20)

# Fallback DirectInput button IDs for unmapped PS4/PS5 & Xbox controllers on Windows
PS_DIRECTINPUT_SHARE = 8
XBOX_DIRECTINPUT_BACK = 6
PS_DIRECTINPUT_L3 = 10
PS_DIRECTINPUT_R3 = 11
PS_DIRECTINPUT_TOUCHPAD = 13

COMBO_TOLERANCE_SEC = 0.200
SELECT_R3_CHORD_MAX_HOLD_SEC = 3.000
SELECT_R3_REVERSE_TOLERANCE_SEC = 0.250
TRIGGER_COOLDOWN_SEC = 1.500
STATS_TOGGLE_COOLDOWN_SEC = 0.550


@dataclass(slots=True)
class LogicalStickState:
    """Tracks button state & timestamps for a single controller."""

    l3_pressed: bool = False
    r3_pressed: bool = False
    select_pressed: bool = False
    touchpad_pressed: bool = False

    l3_down_at: float = -999.0
    r3_down_at: float = -999.0
    select_down_at: float = -999.0
    touchpad_down_at: float = -999.0

    combo_consumed: bool = False
    stats_combo_consumed: bool = False
    touchpad_consumed: bool = False


class GamepadTriggerStateMachine:
    """Deterministic state machine for L3+R3 appraisal, Touchpad long-press, and Select+R3 stats report."""

    def __init__(
        self,
        combo_enabled: bool = True,
        touchpad_long_press_sec: float = 0.6,
        combo_tolerance_sec: float = COMBO_TOLERANCE_SEC,
        cooldown_sec: float = TRIGGER_COOLDOWN_SEC,
        stats_combo_enabled: bool = True,
        stats_cooldown_sec: float = STATS_TOGGLE_COOLDOWN_SEC,
    ) -> None:
        self.combo_enabled = combo_enabled
        self.touchpad_long_press_sec = touchpad_long_press_sec
        self.combo_tolerance_sec = combo_tolerance_sec
        self.cooldown_sec = cooldown_sec
        self.stats_combo_enabled = stats_combo_enabled
        self.stats_cooldown_sec = stats_cooldown_sec

        self._states: dict[int, LogicalStickState] = {}
        self._last_trigger_at: float = -999.0
        self._last_stats_trigger_at: float = -999.0

    def update_settings(
        self,
        combo_enabled: bool,
        touchpad_long_press_sec: float,
        stats_combo_enabled: bool = True,
    ) -> None:
        self.combo_enabled = combo_enabled
        self.touchpad_long_press_sec = touchpad_long_press_sec
        self.stats_combo_enabled = stats_combo_enabled

    def remove_device(self, instance_id: int) -> None:
        self._states.pop(instance_id, None)

    def _state_for(self, instance_id: int) -> LogicalStickState:
        st = self._states.get(instance_id)
        if st is None:
            st = LogicalStickState()
            self._states[instance_id] = st
        return st

    def _can_trigger(self, now: float) -> bool:
        return (now - self._last_trigger_at) >= self.cooldown_sec

    def _can_trigger_stats(self, now: float) -> bool:
        return (now - self._last_stats_trigger_at) >= self.stats_cooldown_sec

    def set_l3(self, instance_id: int, pressed: bool, now: float) -> str | None:
        st = self._state_for(instance_id)
        if pressed == st.l3_pressed:
            return None
        st.l3_pressed = pressed
        if pressed:
            st.l3_down_at = now
            return self._check_combo(st, now)
        st.combo_consumed = False
        return None

    def set_r3(self, instance_id: int, pressed: bool, now: float) -> str | None:
        st = self._state_for(instance_id)
        if pressed == st.r3_pressed:
            return None
        st.r3_pressed = pressed
        if pressed:
            st.r3_down_at = now
            stats_res = self._check_stats_combo(st, now)
            if stats_res is not None:
                return stats_res
            return self._check_combo(st, now)
        st.combo_consumed = False
        st.stats_combo_consumed = False
        return None

    def set_select(self, instance_id: int, pressed: bool, now: float) -> str | None:
        st = self._state_for(instance_id)
        if pressed == st.select_pressed:
            return None
        st.select_pressed = pressed
        if pressed:
            st.select_down_at = now
            return self._check_stats_combo(st, now)
        st.stats_combo_consumed = False
        return None

    def set_touchpad(self, instance_id: int, pressed: bool, now: float) -> None:
        st = self._state_for(instance_id)
        if pressed == st.touchpad_pressed:
            return
        st.touchpad_pressed = pressed
        if pressed:
            st.touchpad_down_at = now
            st.touchpad_consumed = False
        else:
            st.touchpad_consumed = False

    def _check_combo(self, st: LogicalStickState, now: float) -> str | None:
        if not self.combo_enabled or st.select_pressed:
            return None
        if st.l3_pressed and st.r3_pressed and not st.combo_consumed:
            delta = abs(st.l3_down_at - st.r3_down_at)
            if delta <= self.combo_tolerance_sec:
                st.combo_consumed = True
                if self._can_trigger(now):
                    self._last_trigger_at = now
                    return "gamepad:L3+R3"
                logger.debug("Gamepad L3+R3 ignored due to %.1fs cooldown", self.cooldown_sec)
        return None

    def _check_stats_combo(self, st: LogicalStickState, now: float) -> str | None:
        """Match `Select + R3` (either hold Select then press R3 within 3.0s, or simultaneous within 250ms)."""
        if not self.stats_combo_enabled or st.l3_pressed:
            return None
        if st.select_pressed and st.r3_pressed and not st.stats_combo_consumed:
            r3_after_select = st.r3_down_at - st.select_down_at
            valid_chord = (-SELECT_R3_REVERSE_TOLERANCE_SEC) <= r3_after_select <= SELECT_R3_CHORD_MAX_HOLD_SEC
            if valid_chord:
                st.stats_combo_consumed = True
                if self._can_trigger_stats(now):
                    self._last_stats_trigger_at = now
                    return "gamepad:Select+R3"
                logger.debug("Gamepad Select+R3 ignored due to %.2fs cooldown", self.stats_cooldown_sec)
        return None

    def tick(self, now: float) -> str | None:
        """Check time-based holds (Touchpad long-press >= 0.6s)."""
        if self.touchpad_long_press_sec <= 0:
            return None

        for st in self._states.values():
            if st.touchpad_pressed and not st.touchpad_consumed:
                held_sec = now - st.touchpad_down_at
                if held_sec >= self.touchpad_long_press_sec:
                    st.touchpad_consumed = True
                    if self._can_trigger(now):
                        self._last_trigger_at = now
                        return f"gamepad:Touchpad({held_sec:.2f}s)"
                    logger.debug("Gamepad Touchpad hold ignored due to cooldown")
        return None


def _is_playstation_name(name: str) -> bool:
    low = name.lower()
    return any(
        kw in low
        for kw in ("dualsense", "dualshock", "ps4", "ps5", "playstation", "wireless controller")
    )


class GamepadListener:
    """Manages SDL2 GameController / Joystick lifecycle, hotplugging, and 60Hz polling."""

    def __init__(
        self,
        on_trigger: Callable[[str], None],
        combo_enabled: bool = True,
        touchpad_long_press_sec: float = 0.6,
        stats_combo_enabled: bool = True,
        on_stats_trigger: Callable[[str], None] | None = None,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_stats_trigger = on_stats_trigger
        self.fsm = GamepadTriggerStateMachine(
            combo_enabled=combo_enabled,
            touchpad_long_press_sec=touchpad_long_press_sec,
            stats_combo_enabled=stats_combo_enabled,
        )
        self._initialized = False
        # instance_id -> sdl_controller.Controller
        self._controllers: dict[int, sdl_controller.Controller] = {}
        # instance_id -> fallback pygame.joystick.Joystick (for non-GameController devices)
        self._raw_joysticks: dict[int, pygame.joystick.Joystick] = {}
        self._raw_is_ps: dict[int, bool] = {}
        self._last_rescan_at: float = 0.0

    def start(self) -> None:
        if self._initialized:
            return
        try:
            # Initialize SDL video message subsystem (no window created!) so Windows
            # WM_DEVICECHANGE hotplug and background XInput/HIDAPI pump reliably.
            pygame.display.init()
            pygame.joystick.init()
            sdl_controller.init()
            sdl_controller.set_eventstate(True)
            self._initialized = True
            logger.info(
                "SDL2 Gamepad subsystem initialized (SDL=%s, bg_events=%s)",
                ".".join(map(str, pygame.version.SDL)),
                "1",
            )
            self._scan_devices()
        except Exception as exc:
            logger.exception("Failed to initialize SDL2 gamepad subsystem: %s", exc)

    def stop(self) -> None:
        if not self._initialized:
            return
        for ctrl in list(self._controllers.values()):
            try:
                ctrl.quit()
            except Exception:
                pass
        self._controllers.clear()
        self._raw_joysticks.clear()
        self._raw_is_ps.clear()
        try:
            sdl_controller.quit()
            pygame.joystick.quit()
            pygame.display.quit()
            pygame.quit()
        except Exception:
            pass
        self._initialized = False
        logger.info("SDL2 Gamepad subsystem stopped.")

    def update_config(
        self,
        combo_enabled: bool,
        touchpad_long_press_sec: float,
        stats_combo_enabled: bool = True,
    ) -> None:
        self.fsm.update_settings(
            combo_enabled=combo_enabled,
            touchpad_long_press_sec=touchpad_long_press_sec,
            stats_combo_enabled=stats_combo_enabled,
        )

    def _open_device_index(self, device_index: int) -> None:
        try:
            if sdl_controller.is_controller(device_index):
                ctrl = sdl_controller.Controller(device_index)
                ctrl.init()
                joy = ctrl.as_joystick()
                inst_id = joy.get_instance_id()
                if inst_id not in self._controllers:
                    self._controllers[inst_id] = ctrl
                    logger.info(
                        "Gamepad connected [SDL2 GameController] id=%d name='%s'",
                        inst_id,
                        ctrl.name,
                    )
            else:
                joy = pygame.joystick.Joystick(device_index)
                joy.init()
                inst_id = joy.get_instance_id()
                if inst_id not in self._raw_joysticks and inst_id not in self._controllers:
                    name = joy.get_name()
                    self._raw_joysticks[inst_id] = joy
                    self._raw_is_ps[inst_id] = _is_playstation_name(name)
                    logger.info(
                        "Gamepad connected [Raw Joystick fallback] id=%d name='%s' buttons=%d",
                        inst_id,
                        name,
                        joy.get_numbuttons(),
                    )
        except Exception as exc:
            logger.warning("Failed opening gamepad index %d: %s", device_index, exc)

    def _remove_instance(self, instance_id: int) -> None:
        self.fsm.remove_device(instance_id)
        ctrl = self._controllers.pop(instance_id, None)
        if ctrl is not None:
            logger.info("Gamepad disconnected [SDL2 GameController] id=%d", instance_id)
            try:
                ctrl.quit()
            except Exception:
                pass
        joy = self._raw_joysticks.pop(instance_id, None)
        self._raw_is_ps.pop(instance_id, None)
        if joy is not None:
            logger.info("Gamepad disconnected [Raw Joystick] id=%d", instance_id)
            try:
                joy.quit()
            except Exception:
                pass

    def _scan_devices(self) -> None:
        if not self._initialized:
            return
        try:
            count = pygame.joystick.get_count()
            active_total = len(self._controllers) + len(self._raw_joysticks)
            if count != active_total:
                for idx in range(count):
                    self._open_device_index(idx)
        except Exception as exc:
            logger.debug("Gamepad device scan skipped: %s", exc)

    def poll(self) -> None:
        """Pump SDL2 events and check combos/long-presses. Safe to call at ~60Hz on main thread."""
        if not self._initialized:
            return

        now = time.monotonic()
        triggered_source: str | None = None

        try:
            events = pygame.event.get()
        except Exception as exc:
            logger.debug("pygame.event.get() warning: %s", exc)
            return

        for ev in events:
            etype = ev.type

            # Hotplug attach
            if etype in (pygame.CONTROLLERDEVICEADDED, pygame.JOYDEVICEADDED):
                dev_idx = getattr(ev, "device_index", None)
                if dev_idx is not None:
                    self._open_device_index(int(dev_idx))

            # Hotplug detach
            elif etype in (pygame.CONTROLLERDEVICEREMOVED, pygame.JOYDEVICEREMOVED):
                inst_id = getattr(ev, "instance_id", None)
                if inst_id is not None:
                    self._remove_instance(int(inst_id))

            # Standardized SDL2 GameController button events
            elif etype in (pygame.CONTROLLERBUTTONDOWN, pygame.CONTROLLERBUTTONUP):
                pressed = etype == pygame.CONTROLLERBUTTONDOWN
                inst_id = int(getattr(ev, "instance_id", 0))
                btn = int(getattr(ev, "button", -1))

                if btn == BTN_LEFTSTICK:
                    res = self.fsm.set_l3(inst_id, pressed, now)
                    triggered_source = triggered_source or res
                elif btn == BTN_RIGHTSTICK:
                    res = self.fsm.set_r3(inst_id, pressed, now)
                    triggered_source = triggered_source or res
                elif btn == BTN_BACK:
                    res = self.fsm.set_select(inst_id, pressed, now)
                    triggered_source = triggered_source or res
                elif btn == BTN_TOUCHPAD:
                    self.fsm.set_touchpad(inst_id, pressed, now)

            # Fallback Raw Joystick events ONLY for unmapped controllers
            elif etype in (pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP):
                inst_id = int(getattr(ev, "instance_id", -1))
                if inst_id in self._raw_joysticks and inst_id not in self._controllers:
                    pressed = etype == pygame.JOYBUTTONDOWN
                    btn = int(getattr(ev, "button", -1))
                    is_ps = self._raw_is_ps.get(inst_id, False)
                    l3_idx = PS_DIRECTINPUT_L3 if is_ps else 8
                    r3_idx = PS_DIRECTINPUT_R3 if is_ps else 9
                    sel_idx = PS_DIRECTINPUT_SHARE if is_ps else XBOX_DIRECTINPUT_BACK
                    if btn == l3_idx:
                        res = self.fsm.set_l3(inst_id, pressed, now)
                        triggered_source = triggered_source or res
                    elif btn == r3_idx:
                        res = self.fsm.set_r3(inst_id, pressed, now)
                        triggered_source = triggered_source or res
                    elif btn == sel_idx:
                        res = self.fsm.set_select(inst_id, pressed, now)
                        triggered_source = triggered_source or res
                    elif is_ps and btn == PS_DIRECTINPUT_TOUCHPAD:
                        self.fsm.set_touchpad(inst_id, pressed, now)

        # Also poll active SDL2 controllers directly for Select(4), L3(7), R3(8), and Touchpad(20)
        # as belt-and-suspenders in case SDL background mode updates state without event edge.
        for inst_id, ctrl in list(self._controllers.items()):
            try:
                if not ctrl.attached():
                    self._remove_instance(inst_id)
                    continue
                res_s = self.fsm.set_select(inst_id, bool(ctrl.get_button(BTN_BACK)), now)
                res_l = self.fsm.set_l3(inst_id, bool(ctrl.get_button(BTN_LEFTSTICK)), now)
                res_r = self.fsm.set_r3(inst_id, bool(ctrl.get_button(BTN_RIGHTSTICK)), now)
                triggered_source = triggered_source or res_s or res_l or res_r
                try:
                    tp_down = bool(ctrl.get_button(BTN_TOUCHPAD))
                    self.fsm.set_touchpad(inst_id, tp_down, now)
                except Exception:
                    pass
            except Exception:
                pass

        # Periodic lightweight rescan every 2.5s for wireless wake-ups
        if (now - self._last_rescan_at) >= 2.5:
            self._last_rescan_at = now
            self._scan_devices()

        # Check time-based Touchpad long-press (>= 0.6s)
        hold_trigger = self.fsm.tick(now)
        triggered_source = triggered_source or hold_trigger

        if triggered_source:
            logger.info("Gamepad trigger activated via %s", triggered_source)
            if triggered_source == "gamepad:Select+R3" and self._on_stats_trigger is not None:
                self._on_stats_trigger(triggered_source)
            else:
                self._on_trigger(triggered_source)
