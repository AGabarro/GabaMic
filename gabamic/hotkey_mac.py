"""macOS-native global hotkey listener built directly on a Quartz CGEventTap.

Why not pynput on macOS?
  * pynput never re-enables its event tap when macOS disables it with
    ``kCGEventTapDisabledByTimeout``.  That happens when the tap callback is
    slow to acquire the GIL, e.g. while Whisper is transcribing on every CPU
    core.  The listener thread stays alive but receives no more key events,
    so the hotkey silently dies after the first transcription.
  * pynput translates every key event to a character with the Text Input
    Sources (TIS) API from a background thread, which recent macOS releases
    reject.

This listener matches the hotkey by virtual keycode + modifier flags only (no
character translation), re-enables the tap whenever macOS disables it,
re-syncs with the physical keyboard state in case a key-up was missed, and
keeps retrying until the Input Monitoring permission is granted, so no app
restart is needed after granting it.

Same public interface as :class:`gabamic.hotkey.HotkeyListener`.
"""

import logging
import os
import threading
import time

import Quartz as Q

from gabamic.hotkey import _CHAR_VK_MAP

log = logging.getLogger(__name__)

_FLAG_MASKS: dict[str, int] = {
    "alt":   Q.kCGEventFlagMaskAlternate,
    "ctrl":  Q.kCGEventFlagMaskControl,
    "shift": Q.kCGEventFlagMaskShift,
    "cmd":   Q.kCGEventFlagMaskCommand,
}

# macOS virtual keycodes for digits (physical keys, layout-independent)
_DIGIT_VK_MAP: dict[str, int] = {
    "1": 18, "2": 19, "3": 20, "4": 21, "5": 23,
    "6": 22, "7": 26, "8": 28, "9": 25, "0": 29,
}

_TAP_DISABLED = (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput)


class MacHotkeyListener:
    """Fires ``on_start`` when modifier(s)+key are held and ``on_stop`` on release.

    Args:
        on_start / on_stop: callbacks, each run in its own daemon thread.
        modifier: ``"alt"``, ``"ctrl"``, ``"shift"``, ``"cmd"`` or several
                  joined with ``+`` (e.g. ``"cmd+ctrl"``).
        key:      trigger key, a single letter or digit.
    """

    def __init__(self, on_start, on_stop, modifier: str = "alt", key: str = "s") -> None:
        self._on_start = on_start
        self._on_stop = on_stop

        self._required = 0
        for part in (p.strip().lower() for p in modifier.split("+")):
            self._required |= _FLAG_MASKS.get(part, Q.kCGEventFlagMaskControl)

        k = key.lower()
        self._keycode = _CHAR_VK_MAP.get(k, _DIGIT_VK_MAP.get(k))
        if self._keycode is None:
            raise ValueError(f"Unsupported hotkey key {key!r}: use a letter or digit")

        self._pid = os.getpid()
        self._key_down = False
        self._flags = 0
        self._combo = False
        self._swallow = False   # trigger key is being held as part of the hotkey

        self._tap = None
        self._loop = None
        self._running = False
        self._thread: threading.Thread | None = None

        #: True while a working event tap is installed (i.e. Input Monitoring
        #: permission is granted).  Read by the UI to show a warning.
        self.tap_ok = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="GabaMicHotkey", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        loop = self._loop
        if loop is not None:
            Q.CFRunLoopStop(loop)

    # ------------------------------------------------------------------
    # Event tap thread
    # ------------------------------------------------------------------

    def _create_tap(self):
        mask = (
            Q.CGEventMaskBit(Q.kCGEventKeyDown)
            | Q.CGEventMaskBit(Q.kCGEventKeyUp)
            | Q.CGEventMaskBit(Q.kCGEventFlagsChanged)
        )
        return Q.CGEventTapCreate(
            Q.kCGSessionEventTap,
            Q.kCGHeadInsertEventTap,
            # Active tap (not listen-only) so the hotkey keystroke can be
            # swallowed and never reaches the focused app (no "ß" typed,
            # no IDE shortcut fired).  Requires Accessibility permission.
            Q.kCGEventTapOptionDefault,
            mask,
            self._callback,
            None,
        )

    def _run(self) -> None:
        warned = False
        while self._running:
            tap = self._create_tap()
            if tap is None:
                self.tap_ok = False
                if not warned:
                    log.warning(
                        "Could not create keyboard event tap: grant GabaMic "
                        "Input Monitoring + Accessibility permission. Retrying…"
                    )
                    warned = True
                time.sleep(2.0)
                continue

            log.info("Keyboard event tap installed")
            self._tap = tap
            self.tap_ok = True
            source = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
            self._loop = Q.CFRunLoopGetCurrent()
            Q.CFRunLoopAddSource(self._loop, source, Q.kCFRunLoopDefaultMode)
            Q.CGEventTapEnable(tap, True)
            disabled_streak = 0
            try:
                while self._running:
                    Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 0.5, False)
                    if not Q.CGEventTapIsEnabled(tap):
                        # Repeated disabling = macOS does not trust this app
                        # (permission missing / stale after a rebuild).
                        disabled_streak += 1
                        if disabled_streak == 1:
                            log.warning("Event tap was disabled by macOS; re-enabling")
                        elif disabled_streak == 6:
                            log.warning("Event tap keeps being disabled: re-grant "
                                        "Accessibility + Input Monitoring to GabaMic")
                        Q.CGEventTapEnable(tap, True)
                    else:
                        disabled_streak = 0
                    self.tap_ok = disabled_streak < 6
                    self._sync_physical_state()
            except Exception:
                log.exception("Hotkey run loop crashed; recreating event tap")
                time.sleep(1.0)
            finally:
                Q.CFRunLoopRemoveSource(self._loop, source, Q.kCFRunLoopDefaultMode)
                Q.CFMachPortInvalidate(tap)
                self._tap = None
                self._loop = None
                self.tap_ok = False

    def _callback(self, proxy, etype, event, refcon):
        try:
            if etype in _TAP_DISABLED:
                # macOS turned the tap off (slow callback / secure input).
                if self._tap is not None:
                    Q.CGEventTapEnable(self._tap, True)
                return event

            # Ignore the synthetic Cmd+V that our own TextInjector posts.
            if Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUnixProcessID) == self._pid:
                return event

            flags = Q.CGEventGetFlags(event)
            swallow = False
            if etype in (Q.kCGEventKeyDown, Q.kCGEventKeyUp):
                keycode = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
                if keycode == self._keycode:
                    down = etype == Q.kCGEventKeyDown
                    self._key_down = down
                    if down and (flags & self._required) == self._required:
                        self._swallow = True          # incl. auto-repeat
                    swallow = self._swallow
                    if not down:
                        self._swallow = False
            self._flags = flags
            self._update()
            if swallow:
                return None
        except Exception:
            log.exception("Error in hotkey event callback")
        return event

    # ------------------------------------------------------------------
    # Combo state (only touched from the tap thread)
    # ------------------------------------------------------------------

    def _update(self) -> None:
        active = self._key_down and (self._flags & self._required) == self._required
        if active == self._combo:
            return
        self._combo = active
        target = self._on_start if active else self._on_stop
        threading.Thread(target=self._safe_call, args=(target,), daemon=True).start()

    def _sync_physical_state(self) -> None:
        """Recover from a missed key-up (e.g. while the tap was disabled)."""
        if not self._combo:
            return
        state = Q.kCGEventSourceStateHIDSystemState
        self._key_down = bool(Q.CGEventSourceKeyState(state, self._keycode))
        self._flags = Q.CGEventSourceFlagsState(state)
        self._update()

    @staticmethod
    def _safe_call(fn) -> None:
        try:
            fn()
        except Exception:
            log.exception("Hotkey callback raised")
