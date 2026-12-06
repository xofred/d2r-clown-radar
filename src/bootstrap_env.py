"""SDL2 / Qt environment bootstrap.

CRITICAL: This module MUST be imported before `pygame` is imported anywhere so
that SDL2 initializes background joystick events and PlayStation HIDAPI drivers
correctly when Diablo II: Resurrected is in the foreground.
"""

from __future__ import annotations

import os


def configure_runtime_env() -> None:
    """Set SDL2 background input and PlayStation controller HIDAPI hints."""
    # Core requirement: receive gamepad inputs even when D2R owns foreground focus.
    os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
    os.environ.setdefault("SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")

    # Enable native HIDAPI drivers so DualShock 4 & DualSense expose Touchpad click
    # and standardized SDL2 GameController mappings over USB / Bluetooth.
    os.environ.setdefault("SDL_HINT_JOYSTICK_HIDAPI", "1")
    os.environ.setdefault("SDL_HINT_JOYSTICK_HIDAPI_PS4", "1")
    os.environ.setdefault("SDL_HINT_JOYSTICK_HIDAPI_PS5", "1")
    os.environ.setdefault("SDL_HINT_JOYSTICK_HIDAPI_PS4_RUMBLE", "1")
    os.environ.setdefault("SDL_HINT_JOYSTICK_HIDAPI_PS5_RUMBLE", "1")

    # Suppress noisy pygame welcome banner in logs/stdout.
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")


configure_runtime_env()
