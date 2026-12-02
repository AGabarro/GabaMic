"""Global hotkey listener for GabaMic.

Listens for a configurable modifier+key combination and fires start/stop
callbacks without requiring focus on any particular window.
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


class HotkeyListener:
    """Listens for a modifier+key hotkey and fires start/stop callbacks.

    Args:
        on_start:  Called (in a daemon thread) when the hotkey is pressed.
        on_stop:   Called (in a daemon thread) when the hotkey is released.
        modifier:  Modifier key: ``"alt"``, ``"ctrl"``, ``"shift"``, or ``"cmd"``.
                   Defaults to ``"alt"``.
        key:       Trigger key character, e.g. ``"s"`` or ``"r"``.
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
        self._modifier_variants = _MODIFIER_MAP.get(modifier.lower(), _MODIFIER_MAP["alt"])
        self._trigger_char = key.lower()
        # Resolve the trigger key's virtual key code (vk) so we match by physical
        # key position rather than the Unicode char the OS produces.
        # On macOS, Option+S yields char='∫' (vk=1), not 's' (vk=1) — same vk,
        # different char. We store the vk from a plain keypress and match on that.
        # KeyCode.from_char may not resolve vk in a frozen bundle, so we also keep
        # the char fallback and add an explicit char-to-vk table for common keys.
        _CHAR_VK_MAP = {
            "s": 1, "a": 0, "b": 11, "c": 8, "d": 2, "e": 14, "f": 3,
            "g": 5, "h": 4, "i": 34, "j": 38, "k": 40, "l": 37, "m": 46,
            "n": 45, "o": 31, "p": 35, "q": 12, "r": 15, "t": 17, "u": 32,
            "v": 9, "w": 13, "x": 7, "y": 16, "z": 6,
        }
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
        """Replace a dead listener with a new one (called from a daemon thread).

        This is the defensive watchdog: if pynput's internal thread dies for any
        reason (a callback exception that escaped our guard, a system-level hook
        error), we silently swap in a fresh Listener so the pill stays responsive.
        """
        with self._lock:
            self._listener = None
        # Reset state so the new listener starts clean.
        self._held.clear()
        self._recording = False
        if self._active:
            self._start_listener()

    def _is_modifier(self, key) -> bool:
        return key in self._modifier_variants

    def _is_trigger(self, key) -> bool:
        # Primary: match by virtual key code (physical key position).
        # This works even when Option/Alt transforms key.char to a special char.
        if self._trigger_vk is not None and hasattr(key, "vk") and key.vk is not None:
            return key.vk == self._trigger_vk
        # Fallback: char comparison (works on Windows/Linux where Alt doesn't remap chars).
        return (
            hasattr(key, "char")
            and key.char is not None
            and key.char.lower() == self._trigger_char
        )

    def _combo_active(self) -> bool:
        return any(self._is_modifier(k) for k in self._held) and any(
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
            # Callback raised — reset flag so the next press can start a recording.
            self._recording = False

    def _safe_on_stop(self) -> None:
        """Call on_stop; the flag is already cleared before we're called."""
        try:
            self._on_stop()
        except Exception:
            pass
