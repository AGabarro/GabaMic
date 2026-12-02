"""Text injection module for GabaMic.

Pastes text into the currently focused application by temporarily
replacing the clipboard and simulating the OS paste shortcut.
"""

import platform
import time

import pyperclip
from pynput.keyboard import Controller, Key

# macOS uses Cmd+V; Windows and Linux use Ctrl+V.
_PASTE_KEY = Key.cmd if platform.system() == "Darwin" else Key.ctrl


class TextInjector:
    """Injects text into the focused application via clipboard + paste shortcut.

    Works on macOS (Cmd+V), Windows (Ctrl+V), and Linux (Ctrl+V).
    """

    def __init__(self) -> None:
        self._keyboard = Controller()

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
