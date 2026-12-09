"""Text injection module for GabaMic.

Pastes text into the currently focused application by temporarily
replacing the clipboard and simulating the OS paste shortcut.
"""

import platform
import time

import pyperclip
from pynput.keyboard import Controller, Key

# macOS uses Cmd+V; Windows and Linux use Ctrl+V.
_IS_MAC = platform.system() == "Darwin"
_PASTE_KEY = Key.cmd if _IS_MAC else Key.ctrl


class _QuartzKeyboard:
    """Minimal press/release keyboard for macOS that posts CGEvents directly.

    Replaces pynput's Controller on macOS because:
      * pynput resolves ``"v"`` to a keycode through the Text Input Sources
        API from a background thread, which recent macOS versions reject;
      * pynput inherits the physical modifier state, so if the user is still
        holding e.g. Ctrl from the hotkey, the paste becomes Ctrl+Cmd+V.
    Here the event flags are set explicitly: exactly Cmd+V, nothing else.
    """

    _KEYCODES = {"v": 9}

    def __init__(self) -> None:
        import Quartz
        self._q = Quartz
        self._src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStatePrivate)
        self._flags = 0

    def _post(self, keycode: int, down: bool) -> None:
        q = self._q
        ev = q.CGEventCreateKeyboardEvent(self._src, keycode, down)
        q.CGEventSetFlags(ev, self._flags)
        q.CGEventPost(q.kCGHIDEventTap, ev)

    def press(self, key) -> None:
        if key == Key.cmd:      # modifier is carried as a flag on the V events
            self._flags = self._q.kCGEventFlagMaskCommand
        else:
            self._post(self._KEYCODES[key], True)

    def release(self, key) -> None:
        if key == Key.cmd:
            self._flags = 0
        else:
            self._post(self._KEYCODES[key], False)


class TextInjector:
    """Injects text into the focused application via clipboard + paste shortcut.

    Works on macOS (Cmd+V), Windows (Ctrl+V), and Linux (Ctrl+V).
    """

    def __init__(self) -> None:
        self._keyboard = _QuartzKeyboard() if _IS_MAC else Controller()

    def inject(self, text: str) -> None:
        """Paste *text* into the currently focused application.

        Saves the current clipboard, copies *text*, simulates the OS paste
        shortcut, then restores the original clipboard content.  The restore
        runs in a ``finally`` block so the user's clipboard is never lost even
        if the key simulation raises.

        Args:
            text: The string to inject. If empty, returns immediately.
        """
        if not text:
            return

        try:
            previous = pyperclip.paste()
        except Exception:
            previous = ""

        try:
            pyperclip.copy(text)
            time.sleep(0.05)
            self._keyboard.press(_PASTE_KEY)
            self._keyboard.press("v")
            self._keyboard.release("v")
            self._keyboard.release(_PASTE_KEY)
            time.sleep(0.1)
        finally:
            try:
                pyperclip.copy(previous)
            except Exception:
                pass
