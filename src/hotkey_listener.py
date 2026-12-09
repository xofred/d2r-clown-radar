"""Global keyboard hotkey listener (`pynput`) for `F9` appraisal, optional `F10` memory probe, & `Esc` dismiss."""

from __future__ import annotations

from collections.abc import Callable
import logging
import threading

from pynput import keyboard

logger = logging.getLogger(__name__)

MODIFIER_ALIASES: dict[str, str] = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "alt": "alt",
    "option": "alt",
    "alt_l": "alt",
    "alt_r": "alt",
    "alt_gr": "alt",
    "shift": "shift",
    "shift_l": "shift",
    "shift_r": "shift",
    "cmd": "cmd",
    "win": "cmd",
    "super": "cmd",
    "cmd_l": "cmd",
    "cmd_r": "cmd",
}


def normalize_key_token(key: keyboard.Key | keyboard.KeyCode | None) -> str | None:
    """Convert a `pynput` key event object into a lowercase canonical token (e.g. `'f9'`, `'esc'`, `'ctrl'`)."""
    if key is None:
        return None
    if isinstance(key, keyboard.Key):
        name = (key.name or "").lower()
        return MODIFIER_ALIASES.get(name, name)
    if isinstance(key, keyboard.KeyCode):
        if key.char:
            return key.char.lower()
        if key.vk is not None:
            vk = int(key.vk)
            if 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
                return chr(vk).lower()
            if 0x70 <= vk <= 0x87:  # VK_F1 (0x70) .. VK_F24 (0x87)
                return f"f{vk - 0x6F}"
    return None


def parse_hotkey_spec(spec: str) -> tuple[frozenset[str], str]:
    """Parse a hotkey string such as `'f9'` or `'ctrl+shift+f9'` into `(modifiers, main_key)`."""
    cleaned = (spec or "f9").strip().lower().replace("<", "").replace(">", "")
    parts = [p.strip() for p in cleaned.split("+") if p.strip()]
    if not parts:
        return frozenset(), "f9"

    mods: set[str] = set()
    main_key = "f9"
    for p in parts:
        canonical = MODIFIER_ALIASES.get(p, p)
        if canonical in {"ctrl", "alt", "shift", "cmd"}:
            mods.add(canonical)
        else:
            main_key = canonical
    return frozenset(mods), main_key


class GlobalHotkeyListener:
    """Non-suppressing global keyboard listener (`F9` appraisal + optional `F10` memory probe + `Esc` dismiss)."""

    def __init__(
        self,
        hotkey_spec: str,
        on_trigger: Callable[[str], None],
        on_escape: Callable[[], None],
        probe_hotkey_spec: str = "f10",
        probe_enabled: bool = False,
        on_probe_trigger: Callable[[str], None] | None = None,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_escape = on_escape
        self._on_probe_trigger = on_probe_trigger
        self._lock = threading.Lock()

        self._required_mods, self._target_key = parse_hotkey_spec(hotkey_spec)
        self._hotkey_spec = hotkey_spec
        self._target_held: bool = False

        self._probe_mods, self._probe_key = parse_hotkey_spec(probe_hotkey_spec)
        self._probe_spec = probe_hotkey_spec
        self._probe_enabled = probe_enabled
        self._probe_held: bool = False

        self._pressed_mods: set[str] = set()
        self._listener: keyboard.Listener | None = None

    def update_hotkey(self, hotkey_spec: str) -> None:
        with self._lock:
            self._required_mods, self._target_key = parse_hotkey_spec(hotkey_spec)
            self._hotkey_spec = hotkey_spec
            self._target_held = False
        logger.info("Global keyboard hotkey updated to '%s'", hotkey_spec)

    def update_probe_hotkey(self, probe_spec: str, enabled: bool) -> None:
        with self._lock:
            self._probe_mods, self._probe_key = parse_hotkey_spec(probe_spec)
            self._probe_spec = probe_spec
            self._probe_enabled = enabled
            self._probe_held = False
        logger.info("Memory probe hotkey updated to '%s' (enabled=%s)", probe_spec, enabled)

    def start(self) -> None:
        if self._listener is not None:
            return
        try:
            self._listener = keyboard.Listener(
                on_press=self._handle_press,
                on_release=self._handle_release,
                suppress=False,
            )
            self._listener.daemon = True
            self._listener.start()
            logger.info(
                "Global keyboard hotkey listener started (appraise='%s', probe='%s'[enabled=%s], Esc=dismiss)",
                self._hotkey_spec,
                self._probe_spec,
                self._probe_enabled,
            )
        except Exception as exc:
            logger.warning("Failed to start global keyboard listener: %s", exc)
            self._listener = None

    def stop(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
            logger.info("Global keyboard hotkey listener stopped.")

    def _handle_press(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        token = normalize_key_token(key)
        if not token:
            return

        if token == "esc":
            self._on_escape()
            return

        fire_appraise: str | None = None
        fire_probe: str | None = None

        with self._lock:
            if token in {"ctrl", "alt", "shift", "cmd"}:
                self._pressed_mods.add(token)
                return

            if token == self._target_key and not self._target_held:
                if self._required_mods.issubset(self._pressed_mods):
                    self._target_held = True
                    fire_appraise = f"keyboard:{self._hotkey_spec.upper()}"

            if (
                self._probe_enabled
                and self._on_probe_trigger is not None
                and token == self._probe_key
                and not self._probe_held
            ):
                if self._probe_mods.issubset(self._pressed_mods):
                    self._probe_held = True
                    fire_probe = f"keyboard:{self._probe_spec.upper()}"

        if fire_appraise:
            logger.info("Keyboard appraisal hotkey triggered via %s", fire_appraise)
            self._on_trigger(fire_appraise)
        elif fire_probe and self._on_probe_trigger is not None:
            logger.info("Memory probe hotkey triggered via %s", fire_probe)
            self._on_probe_trigger(fire_probe)

    def _handle_release(self, key: keyboard.Key | keyboard.KeyCode | None) -> None:
        token = normalize_key_token(key)
        if not token:
            return
        with self._lock:
            if token in {"ctrl", "alt", "shift", "cmd"}:
                self._pressed_mods.discard(token)
            if token == self._target_key:
                self._target_held = False
            if token == self._probe_key:
                self._probe_held = False
