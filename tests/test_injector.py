"""Unit tests for gabamic.injector.TextInjector.

All tests run without a real keyboard or clipboard daemon; pynput's
Controller and pyperclip are fully mocked.
"""

from unittest.mock import MagicMock, call, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_injector():
    """Return a TextInjector with a mocked keyboard controller."""
    with patch("gabamic.injector.Controller") as MockController:
        from gabamic.injector import TextInjector

        injector = TextInjector.__new__(TextInjector)
        injector._keyboard = MockController.return_value
        return injector, injector._keyboard


# ---------------------------------------------------------------------------
# Empty string is a no-op
# ---------------------------------------------------------------------------

def test_inject_empty_string_is_noop():
    """inject('') must not touch the clipboard or send any keys."""
    injector, mock_kbd = _make_injector()

    with patch("gabamic.injector.pyperclip") as mock_clip:
        injector.inject("")

    mock_clip.copy.assert_not_called()
    mock_kbd.press.assert_not_called()
    mock_kbd.release.assert_not_called()


# ---------------------------------------------------------------------------
# Normal inject: clipboard copy + paste key
# ---------------------------------------------------------------------------

def test_inject_copies_text_and_sends_paste():
    """inject(text) must copy text to the clipboard and simulate the paste key."""
    injector, mock_kbd = _make_injector()

    with patch("gabamic.injector.pyperclip") as mock_clip, \
         patch("gabamic.injector.time.sleep"):
        mock_clip.paste.return_value = "original"
        injector.inject("hello world")

    # pyperclip.copy was called with the target text at some point
    copy_calls = [str(c.args[0]) for c in mock_clip.copy.call_args_list]
    assert "hello world" in copy_calls, f"Expected 'hello world' in copy calls: {copy_calls}"

    # Both press + release were called (paste shortcut sent)
    assert mock_kbd.press.call_count >= 2
    assert mock_kbd.release.call_count >= 2


# ---------------------------------------------------------------------------
# Clipboard is restored after inject()
# ---------------------------------------------------------------------------

def test_inject_restores_clipboard_after_success():
    """The original clipboard content must be restored after a successful inject."""
    injector, mock_kbd = _make_injector()

    with patch("gabamic.injector.pyperclip") as mock_clip, \
         patch("gabamic.injector.time.sleep"):
        mock_clip.paste.return_value = "original content"
        injector.inject("transcribed text")

    # Last copy() call should restore the original clipboard
    last_copy_arg = mock_clip.copy.call_args_list[-1].args[0]
    assert last_copy_arg == "original content", (
        f"Expected clipboard restored to 'original content', got {last_copy_arg!r}"
    )


def test_inject_restores_clipboard_even_if_paste_raises():
    """Clipboard must be restored even when the key simulation raises."""
    injector, mock_kbd = _make_injector()
    mock_kbd.press.side_effect = OSError("key sim failed")

    with patch("gabamic.injector.pyperclip") as mock_clip, \
         patch("gabamic.injector.time.sleep"):
        mock_clip.paste.return_value = "precious clipboard"
        with pytest.raises(OSError):
            injector.inject("some text")

    last_copy_arg = mock_clip.copy.call_args_list[-1].args[0]
    assert last_copy_arg == "precious clipboard", (
        f"Expected clipboard restored to 'precious clipboard', got {last_copy_arg!r}"
    )
