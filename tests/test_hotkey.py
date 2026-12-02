"""Unit tests for gabamic.hotkey.HotkeyListener.

No real keyboard is required — pynput's Listener is mocked, and key events
are injected directly by calling _on_press / _on_release.
"""

import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from gabamic.hotkey import HotkeyListener
from pynput.keyboard import Key


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_listener(on_start=None, on_stop=None, **kwargs):
    """Return a HotkeyListener with a mocked pynput Listener."""
    on_start = on_start or (lambda: None)
    on_stop = on_stop or (lambda: None)
    with patch("gabamic.hotkey.Listener") as MockListener:
        listener = HotkeyListener(on_start=on_start, on_stop=on_stop, **kwargs)
        listener._mock_listener_cls = MockListener
        # start() will call _start_listener, which creates a real mock instance
        return listener, MockListener


def _press(listener, *keys):
    """Simulate pressing a sequence of keys."""
    for k in keys:
        listener._on_press(k)


def _release(listener, *keys):
    """Simulate releasing a sequence of keys."""
    for k in keys:
        listener._on_release(k)


def _make_char_key(char):
    """Return a mock key with a .char attribute."""
    k = MagicMock()
    k.char = char
    return k


# ---------------------------------------------------------------------------
# on_start fires when Alt+S is pressed
# ---------------------------------------------------------------------------

def test_on_start_fires_on_alt_s_press():
    """Pressing Alt+S must call on_start exactly once."""
    fired = threading.Event()

    def on_start():
        fired.set()

    listener, _ = _make_listener(on_start=on_start)

    _press(listener, Key.alt, _make_char_key("s"))

    assert fired.wait(timeout=1.0), "on_start was not called after Alt+S press"


# ---------------------------------------------------------------------------
# on_stop fires when Alt+S is released
# ---------------------------------------------------------------------------

def test_on_stop_fires_on_alt_s_release():
    """Releasing Alt+S while recording must call on_stop exactly once."""
    stop_fired = threading.Event()

    def on_stop():
        stop_fired.set()

    listener, _ = _make_listener(on_stop=on_stop)

    # Press Alt+S to start, then release S to trigger stop.
    s_key = _make_char_key("s")
    _press(listener, Key.alt, s_key)
    time.sleep(0.05)   # let on_start thread dispatch
    _release(listener, s_key)

    assert stop_fired.wait(timeout=1.0), "on_stop was not called after Alt+S release"


# ---------------------------------------------------------------------------
# Listener can be stopped and restarted cleanly
# ---------------------------------------------------------------------------

def test_listener_stop_and_restart():
    """stop() then start() must leave the listener ready to fire callbacks."""
    fired = threading.Event()

    def on_start():
        fired.set()

    with patch("gabamic.hotkey.Listener") as MockListener:
        listener = HotkeyListener(on_start=on_start, on_stop=lambda: None)

        listener.start()
        listener.stop()

        assert listener._listener is None
        assert listener._active is False

        # Restart and verify a new Listener is created.
        listener.start()
        assert listener._listener is not None
        assert listener._active is True

        # Simulate Alt+S to confirm callbacks still work after restart.
        _press(listener, Key.alt, _make_char_key("s"))
        assert fired.wait(timeout=1.0), "on_start did not fire after stop+restart"


# ---------------------------------------------------------------------------
# A callback exception does NOT kill the listener state
# ---------------------------------------------------------------------------

def test_callback_exception_does_not_lock_recording():
    """If on_start raises, _recording must be reset so the next press works."""
    call_count = [0]

    def flaky_start():
        call_count[0] += 1
        raise RuntimeError("simulated callback failure")

    second_fired = threading.Event()

    def good_start():
        call_count[0] += 1
        second_fired.set()

    # First use: flaky callback
    listener, _ = _make_listener(on_start=flaky_start)

    s_key = _make_char_key("s")
    _press(listener, Key.alt, s_key)
    # Wait for the daemon thread to finish so _recording is reset.
    time.sleep(0.1)

    # Verify _recording was reset by the exception handler.
    assert listener._recording is False, (
        "_recording must be False after on_start raised; pill would be stuck otherwise"
    )

    # Second use with a good callback (swap in directly).
    listener._on_start = good_start
    _press(listener, Key.alt, s_key)

    assert second_fired.wait(timeout=1.0), (
        "on_start was not called on second press after a prior callback exception"
    )


# ---------------------------------------------------------------------------
# Combo requires BOTH modifier and trigger key
# ---------------------------------------------------------------------------

def test_modifier_alone_does_not_fire():
    """Pressing Alt alone must not trigger on_start."""
    fired = threading.Event()
    listener, _ = _make_listener(on_start=lambda: fired.set())

    _press(listener, Key.alt)
    time.sleep(0.05)

    assert not fired.is_set(), "on_start must not fire on modifier-only press"


def test_trigger_alone_does_not_fire():
    """Pressing S alone (no modifier) must not trigger on_start."""
    fired = threading.Event()
    listener, _ = _make_listener(on_start=lambda: fired.set())

    _press(listener, _make_char_key("s"))
    time.sleep(0.05)

    assert not fired.is_set(), "on_start must not fire on trigger-only press"
