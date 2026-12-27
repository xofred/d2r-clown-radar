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
    """Non-suppressing global keyboard listener (`F9` appraisal + `F10` companion probe + `F11` stats + `Esc`)."""

    def __init__(
        self,
        hotkey_spec: str,
        on_trigger: Callable[[str], None],
        on_escape: Callable[[], None],
        probe_hotkey_spec: str = "f10",
        probe_enabled: bool = False,
        on_probe_trigger: Callable[[str], None] | None = None,
        stats_hotkey_spec: str = "f11",
        stats_enabled: bool = True,
        on_stats_trigger: Callable[[str], None] | None = None,
        career_hotkey_spec: str = "shift+f11",
        career_enabled: bool = True,
        on_career_trigger: Callable[[str], None] | None = None,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_escape = on_escape
        self._on_probe_trigger = on_probe_trigger
        self._on_stats_trigger = on_stats_trigger
        self._on_career_trigger = on_career_trigger
        self._lock = threading.Lock()

        self._required_mods, self._target_key = parse_hotkey_spec(hotkey_spec)
        self._hotkey_spec = hotkey_spec
        self._target_held: bool = False

        self._probe_mods, self._probe_key = parse_hotkey_spec(probe_hotkey_spec)
        self._probe_spec = probe_hotkey_spec
        self._probe_enabled = probe_enabled
        self._probe_held: bool = False

        self._stats_spec = (stats_hotkey_spec or "").strip()
        if self._stats_spec:
            self._stats_mods, self._stats_key = parse_hotkey_spec(self._stats_spec)
        else:
            self._stats_mods, self._stats_key = frozenset(), ""
        self._stats_enabled = bool(stats_enabled and self._stats_key)
        self._stats_held: bool = False

        self._career_spec = (career_hotkey_spec or "").strip()
        if self._career_spec:
            self._career_mods, self._career_key = parse_hotkey_spec(self._career_spec)
        else:
            self._career_mods, self._career_key = frozenset(), ""
        self._career_enabled = bool(career_enabled and self._career_key and self._on_career_trigger is not None)
        self._career_held: bool = False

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

    def update_stats_hotkey(self, stats_spec: str, enabled: bool = True) -> None:
        with self._lock:
            self._stats_spec = (stats_spec or "").strip()
            if self._stats_spec:
                self._stats_mods, self._stats_key = parse_hotkey_spec(self._stats_spec)
            else:
                self._stats_mods, self._stats_key = frozenset(), ""
            self._stats_enabled = bool(enabled and self._stats_key)
            self._stats_held = False
        logger.info("Stats report hotkey updated to '%s' (enabled=%s)", self._stats_spec, self._stats_enabled)

    def update_career_hotkey(self, career_spec: str, enabled: bool = True) -> None:
        with self._lock:
            self._career_spec = (career_spec or "").strip()
            if self._career_spec:
                self._career_mods, self._career_key = parse_hotkey_spec(self._career_spec)
            else:
                self._career_mods, self._career_key = frozenset(), ""
            self._career_enabled = bool(enabled and self._career_key and self._on_career_trigger is not None)
            self._career_held = False
        logger.info("Career ledger hotkey updated to '%s' (enabled=%s)", self._career_spec, self._career_enabled)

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
                "Global keyboard hotkey listener started (appraise='%s', probe='%s'[enabled=%s], "
                "stats='%s'[enabled=%s], career='%s'[enabled=%s], Esc=dismiss)",
                self._hotkey_spec,
                self._probe_spec,
                self._probe_enabled,
                self._stats_spec or "disabled",
                self._stats_enabled,
                self._career_spec or "disabled",
                self._career_enabled,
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

        chosen_kind: str | None = None
        chosen_label: str | None = None

        with self._lock:
            if token in {"ctrl", "alt", "shift", "cmd"}:
                self._pressed_mods.add(token)
                return

            matches: list[tuple[int, str, str]] = []
            if token == self._target_key and not self._target_held:
                if self._required_mods.issubset(self._pressed_mods):
                    matches.append((len(self._required_mods), "appraise", f"keyboard:{self._hotkey_spec.upper()}"))

            if (
                self._probe_enabled
                and self._on_probe_trigger is not None
                and token == self._probe_key
                and not self._probe_held
            ):
                if self._probe_mods.issubset(self._pressed_mods):
                    matches.append((len(self._probe_mods), "probe", f"keyboard:{self._probe_spec.upper()}"))

            if (
                self._stats_enabled
                and self._on_stats_trigger is not None
                and token == self._stats_key
                and not self._stats_held
            ):
                if self._stats_mods.issubset(self._pressed_mods):
                    matches.append((len(self._stats_mods), "stats", f"keyboard:{self._stats_spec.upper()}"))

            if (
                self._career_enabled
                and self._on_career_trigger is not None
                and token == self._career_key
                and not self._career_held
            ):
                if self._career_mods.issubset(self._pressed_mods):
                    matches.append((len(self._career_mods), "career", f"keyboard:{self._career_spec.upper()}"))

            if matches:
                # Prefer the most specific modifier chord (e.g. `Shift+F11` over plain `F11`)
                matches.sort(key=lambda item: item[0], reverse=True)
                _, chosen_kind, chosen_label = matches[0]
                if chosen_kind == "appraise":
                    self._target_held = True
                elif chosen_kind == "probe":
                    self._probe_held = True
                elif chosen_kind == "stats":
                    self._stats_held = True
                elif chosen_kind == "career":
                    self._career_held = True

        if chosen_kind == "appraise" and chosen_label:
            logger.info("Keyboard appraisal hotkey triggered via %s", chosen_label)
            self._on_trigger(chosen_label)
        elif chosen_kind == "probe" and chosen_label and self._on_probe_trigger is not None:
            logger.info("Memory probe hotkey triggered via %s", chosen_label)
            self._on_probe_trigger(chosen_label)
        elif chosen_kind == "stats" and chosen_label and self._on_stats_trigger is not None:
            logger.info("Stats report hotkey triggered via %s", chosen_label)
            self._on_stats_trigger(chosen_label)
        elif chosen_kind == "career" and chosen_label and self._on_career_trigger is not None:
            logger.info("Career ledger hotkey triggered via %s", chosen_label)
            self._on_career_trigger(chosen_label)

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
            if token == self._stats_key:
                self._stats_held = False
            if token == self._career_key:
                self._career_held = False
