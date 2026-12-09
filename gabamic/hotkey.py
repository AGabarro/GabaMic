"""Global hotkey listener for GabaMic.

Listens for a configurable modifier+key combination and fires start/stop
callbacks without requiring focus on any particular window.

The ``modifier`` config key accepts a single modifier name (``"alt"``,
``"ctrl"``, ``"shift"``, ``"cmd"``) or two joined with ``+``
(e.g. ``"cmd+ctrl"``).  All listed modifiers must be held simultaneously
together with the trigger key to fire.
"""

import threading

from pynput.keyboard import Key, KeyCode, Listener

# Maps config string names to the set of pynput Key variants to watch.
# Left/right variants are included so any physical key triggers the combo.
_MODIFIER_MAP: dict[str, tuple] = {
    "alt":   (Key.alt,   Key.alt_l,   Key.alt_r),
    "ctrl":  (Key.ctrl,  Key.ctrl_l,  Key.ctrl_r),
    "shift": (Key.shift, Key.shift_l, Key.shift_r),
    "cmd":   (Key.cmd,   Key.cmd_l,   Key.cmd_r),
}

# macOS virtual key codes for a-z (physical key position, layout-independent).
# When a modifier like Option/Alt is held, key.char changes (e.g. Option+S = 'ß')
# but vk stays constant for the physical key.
_CHAR_VK_MAP: dict[str, int] = {
    "a": 0,  "s": 1,  "d": 2,  "f": 3,  "h": 4,  "g": 5,  "z": 6,
    "x": 7,  "c": 8,  "v": 9,  "b": 11, "q": 12, "w": 13, "e": 14,
    "r": 15, "y": 16, "t": 17, "u": 32, "i": 34, "o": 31, "p": 35,
    "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
}


class HotkeyListener:
    """Listens for a modifier+key hotkey and fires start/stop callbacks.

    Args:
        on_start:  Called (in a daemon thread) when the hotkey is pressed.
        on_stop:   Called (in a daemon thread) when the hotkey is released.
        modifier:  One modifier or two joined with ``+``:
                   ``"alt"``, ``"ctrl"``, ``"shift"``, ``"cmd"``,
                   ``"cmd+ctrl"``, ``"ctrl+shift"``, etc.
                   Defaults to ``"alt"``.
        key:       Trigger key character, e.g. ``"g"`` or ``"s"``.
                   Defaults to ``"s"``.
    """

    def __init__(
        self,
        on_start,
        on_stop,
        modifier: str = "alt",
        key: str = "s",
    ) -> None:
        self._on_start = on_start
        self._on_stop = on_stop

        # Support one OR two modifiers separated by "+", e.g. "cmd+ctrl".
        parts = [p.strip().lower() for p in modifier.split("+")]
        self._modifier_sets: list[tuple] = [
            _MODIFIER_MAP.get(p, _MODIFIER_MAP["ctrl"]) for p in parts
        ]

        self._trigger_char = key.lower()
        # Prefer vk lookup (physical key, layout-independent on macOS).
        self._trigger_vk: int | None = _CHAR_VK_MAP.get(key.lower())
        if self._trigger_vk is None:
            try:
                _probe = KeyCode.from_char(key.lower())
                self._trigger_vk = _probe.vk
            except Exception:
                pass

        self._held: set = set()
        self._recording = False
        self._listener: Listener | None = None
        self._active = False          # True between start() and stop()
        self._lock = threading.Lock() # guards _listener replacement during restart

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """Start the background keyboard listener (non-blocking)."""
        self._active = True
        self._start_listener()

    def stop(self) -> None:
        """Stop the background keyboard listener."""
        self._active = False
        with self._lock:
            if self._listener is not None:
                self._listener.stop()
                self._listener = None

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _start_listener(self) -> None:
        """Create and start a fresh pynput Listener."""
        listener = Listener(
            on_press=self._on_press,
            on_release=self._on_release,
        )
        listener.start()
        with self._lock:
            self._listener = listener

    def _restart_listener(self) -> None:
        """Replace a dead listener with a new one (called from a daemon thread)."""
        with self._lock:
            self._listener = None
        self._held.clear()
        self._recording = False
        if self._active:
            self._start_listener()

    def _is_modifier(self, key) -> bool:
        return any(key in variants for variants in self._modifier_sets)

    def _all_modifiers_held(self) -> bool:
        """Return True only when every required modifier set has at least one key held."""
        return all(
            any(k in self._held for k in variants)
            for variants in self._modifier_sets
        )

    def _is_trigger(self, key) -> bool:
        # Primary: match by virtual key code (physical key position).
        # This works even when a modifier transforms key.char (e.g. Option+G = 'copyright').
        vk = getattr(key, "vk", None)
        if self._trigger_vk is not None and isinstance(vk, int):
            return vk == self._trigger_vk
        # Fallback: char comparison (Windows/Linux where modifiers don't remap chars).
        return (
            hasattr(key, "char")
            and key.char is not None
            and key.char.lower() == self._trigger_char
        )

    def _combo_active(self) -> bool:
        return self._all_modifiers_held() and any(
            self._is_trigger(k) for k in self._held
        )

    def _on_press(self, key) -> None:
        try:
            self._held.add(key)
            if self._combo_active() and not self._recording:
                self._recording = True
                threading.Thread(
                    target=self._safe_on_start, daemon=True
                ).start()
        except Exception:
            pass

    def _on_release(self, key) -> None:
        try:
            self._held.discard(key)
            if self._recording and not self._combo_active():
                self._recording = False
                threading.Thread(
                    target=self._safe_on_stop, daemon=True
                ).start()
        except Exception:
            pass

    def _safe_on_start(self) -> None:
        """Call on_start, resetting _recording if it raises."""
        try:
            self._on_start()
        except Exception:
            self._recording = False

    def _safe_on_stop(self) -> None:
        """Call on_stop; the flag is already cleared before we're called."""
        try:
            self._on_stop()
        except Exception:
            pass
