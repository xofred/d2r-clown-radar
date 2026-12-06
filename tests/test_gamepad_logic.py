"""Tests for SDL2 env bootstrap, L3+R3 200ms tolerance/1.5s cooldown, Touchpad 0.6s hold, and hotkeys."""

from __future__ import annotations

import os

import src.bootstrap_env  # noqa: F401
from src.gamepad_listener import GamepadTriggerStateMachine
from src.hotkey_listener import parse_hotkey_spec


def test_sdl_background_env_vars_configured() -> None:
    assert os.environ.get("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS") == "1"
    assert os.environ.get("SDL_HINT_JOYSTICK_HIDAPI_PS4") == "1"
    assert os.environ.get("SDL_HINT_JOYSTICK_HIDAPI_PS5") == "1"


def test_l3_r3_combo_within_200ms_triggers_and_enforces_cooldown() -> None:
    fsm = GamepadTriggerStateMachine(combo_enabled=True, touchpad_long_press_sec=0.6)

    # Press L3 at t=10.00, R3 at t=10.14 (140ms <= 200ms tolerance) -> MUST trigger
    assert fsm.set_l3(0, True, 10.00) is None
    res = fsm.set_r3(0, True, 10.14)
    assert res == "gamepad:L3+R3"

    # Release both
    fsm.set_l3(0, False, 10.30)
    fsm.set_r3(0, False, 10.32)

    # Attempt re-trigger at t=11.00 (only 0.86s after 10.14 < 1.5s cooldown) -> BLOCKED
    fsm.set_l3(0, True, 10.98)
    assert fsm.set_r3(0, True, 11.00) is None

    fsm.set_l3(0, False, 11.10)
    fsm.set_r3(0, False, 11.10)

    # Re-trigger at t=11.75 (> 1.5s after 10.14) -> ALLOWED
    fsm.set_l3(0, True, 11.70)
    assert fsm.set_r3(0, True, 11.75) == "gamepad:L3+R3"


def test_l3_r3_outside_200ms_does_not_false_trigger() -> None:
    fsm = GamepadTriggerStateMachine(combo_enabled=True, touchpad_long_press_sec=0.6)

    # Player holds L3 while running at t=1.00, presses R3 450ms later -> MUST NOT trigger
    assert fsm.set_l3(0, True, 1.00) is None
    assert fsm.set_r3(0, True, 1.45) is None


def test_ps_touchpad_long_press_0_6s_fires_once() -> None:
    fsm = GamepadTriggerStateMachine(combo_enabled=True, touchpad_long_press_sec=0.6)

    # Short tap (0.30s) -> opens map in D2R, MUST NOT trigger ClownRadar
    fsm.set_touchpad(1, True, 5.00)
    assert fsm.tick(5.30) is None
    fsm.set_touchpad(1, False, 5.31)
    assert fsm.tick(5.70) is None

    # Long press (>= 0.60s) -> triggers ONCE at 0.62s, does not repeat while still held at 1.50s
    fsm.set_touchpad(1, True, 20.00)
    assert fsm.tick(20.55) is None
    fired = fsm.tick(20.62)
    assert fired is not None and fired.startswith("gamepad:Touchpad")
    assert fsm.tick(21.80) is None
    fsm.set_touchpad(1, False, 22.00)


def test_hotkey_parser() -> None:
    assert parse_hotkey_spec("f9") == (frozenset(), "f9")
    assert parse_hotkey_spec("Ctrl+Shift+F9") == (frozenset({"ctrl", "shift"}), "f9")
    assert parse_hotkey_spec("alt+f10") == (frozenset({"alt"}), "f10")
