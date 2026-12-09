"""GabaMic — macOS menu bar entry point.

Hold Alt+S to record, release to transcribe and inject the text.

Visual feedback:
  • Menu bar icon — 🎙 idle · 🔴 recording · ⏳ transcribing
  • Floating HUD   — always-on-top pill (turquoise / orange theme)
                     Drag it anywhere on screen to reposition.
                     Auto-hides 2.5 s after text is injected, then returns
                     to the idle animated logo.

Colour palette:
  Turquoise  #00FFEF  — idle / done indicator, text, border glow
  Orange     #FF6200  — recording / transcribing indicator
"""

import json
import logging
import pathlib
import queue
import shutil
import sys
import threading
import time

import numpy as np
import rumps

from gabamic.audio import AudioRecorder
from gabamic.hotkey_mac import MacHotkeyListener
from gabamic.injector import TextInjector
from gabamic.transcriber import Transcriber

_FROZEN      = getattr(sys, "frozen", False)
_BUNDLE_DIR  = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).parent))
_ICON_PATH   = _BUNDLE_DIR / "GabaMic.png"
_SUPPORT_DIR = pathlib.Path.home() / "Library" / "Application Support" / "GabaMic"
LOG_PATH     = pathlib.Path.home() / "Library" / "Logs" / "GabaMic" / "gabamic.log"


def _find_config() -> pathlib.Path:
    """Return a user-writable config.json.

    In the .app bundle the shipped config lives inside the (signed) bundle,
    so on first launch it is copied to
    ~/Library/Application Support/GabaMic/config.json — edit that one.
    From source, the repo's config.json is used directly.
    """
    if not _FROZEN:
        return pathlib.Path(__file__).parent / "config.json"
    user_cfg = _SUPPORT_DIR / "config.json"
    if not user_cfg.exists():
        _SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
        bundled = _BUNDLE_DIR / "config.json"
        if bundled.exists():
            shutil.copy(bundled, user_cfg)
    return user_cfg


CONFIG_PATH = _find_config()

log = logging.getLogger("gabamic")


def _setup_logging() -> None:
    """Log to ~/Library/Logs/GabaMic/gabamic.log (the .app has no console)."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_PATH, encoding="utf-8")]
    if not _FROZEN:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s",
        handlers=handlers,
    )
    sys.excepthook = lambda *exc: log.critical("Uncaught exception", exc_info=exc)
    threading.excepthook = lambda a: log.critical(
        "Uncaught exception in thread %s", a.thread.name if a.thread else "?",
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback),
    )


def _permissions_ok() -> bool:
    """True when this process may post synthetic key events (needed to paste)."""
    try:
        import Quartz
        return bool(Quartz.CGPreflightPostEventAccess()) and \
            bool(Quartz.CGPreflightListenEventAccess())
    except Exception:
        return True


def _request_permissions() -> None:
    """Trigger the macOS permission prompts (no-op if already granted)."""
    try:
        import Quartz
        import HIServices
        if not Quartz.CGPreflightListenEventAccess():
            Quartz.CGRequestListenEventAccess()      # Input Monitoring (hotkey)
        if not Quartz.CGPreflightPostEventAccess():
            Quartz.CGRequestPostEventAccess()        # Accessibility (Cmd+V paste)
        HIServices.AXIsProcessTrustedWithOptions(
            {HIServices.kAXTrustedCheckOptionPrompt: True}
        )
    except Exception:
        log.exception("Permission request failed")


def _open_privacy_settings(_sender=None) -> None:
    import subprocess
    subprocess.Popen([
        "open",
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    ])

LANGUAGE_CYCLE = [
    (None, "Auto (English / Spanish)"),
    ("en", "English"),
    ("es", "Spanish"),
]

# Theme colours (normalised 0–1 for AppKit; hex for CSS)
_TEAL = (0.000, 1.000, 0.937, 1.0)   # #00FFEF


# ---------------------------------------------------------------------------
# Pill HTML — all states rendered by JavaScript; body is a drag region
# ---------------------------------------------------------------------------

_PILL_HTML_MAC = """\
<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

html, body {
  width: 240px; height: 44px;
  background: transparent;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: -apple-system, "SF Pro Text", "Helvetica Neue", sans-serif;
  -webkit-font-smoothing: antialiased;
  user-select: none;
}

/* ── Idle: animated G logo ──────────────────────────────────────── */
#idle-view {
  display: flex; align-items: center; justify-content: center;
  width: 100%; height: 100%; position: relative;
}
.aura {
  position: absolute; width: 42%; height: 78%; border-radius: 50%;
  background: radial-gradient(ellipse at center,
    rgba(0,255,239,.13) 0%, rgba(255,98,0,.06) 45%, transparent 70%);
  animation: aura 3.5s cubic-bezier(.45,0,.55,1) infinite;
  pointer-events: none;
}
@keyframes aura {
  0%,100% { transform: scale(.88); opacity: .50; }
  50%     { transform: scale(1.12); opacity: .95; }
}
.logo-svg {
  position: relative; height: 64%; width: auto;
  animation: breathe 3.5s cubic-bezier(.45,0,.55,1) infinite;
  pointer-events: none;
}
@keyframes breathe {
  0%,100% {
    filter: drop-shadow(0 0 2px rgba(0,255,239,.32));
    transform: scale(.97);
  }
  50% {
    filter: drop-shadow(0 0 7px rgba(0,255,239,.70))
            drop-shadow(0 0 16px rgba(0,255,239,.28));
    transform: scale(1.04);
  }
}

/* ── Status row (recording / transcribing / done) ────────────────── */
#status-view {
  display: none;
  align-items: center;
  gap: 8px;
  padding: 0 20px;
  width: 100%;
}

/* Waveform bars — recording */
.waveform { display: flex; align-items: center; gap: 2px; flex-shrink: 0; }
.wbar {
  width: 2.5px; border-radius: 2px;
  background: #FF6200;
  box-shadow: 0 0 3px rgba(255,98,0,.85);
}
.wbar:nth-child(1) { animation: wave .88s ease-in-out -0.38s infinite; }
.wbar:nth-child(2) { animation: wave .88s ease-in-out -0.18s infinite; }
.wbar:nth-child(3) { animation: wave .88s ease-in-out  0.02s infinite; }
.wbar:nth-child(4) { animation: wave .88s ease-in-out -0.28s infinite; }
@keyframes wave {
  0%,100% { height: 4px;  opacity: .60; }
  50%     { height: 12px; opacity: 1.0; }
}

/* State dot */
.dot { width: 6px; height: 6px; border-radius: 50%; flex-shrink: 0; }
.dot.transcribing {
  background: rgba(255,98,0,.80);
  animation: pulse .88s ease-in-out infinite;
}
.dot.done { background: #00FFEF; box-shadow: 0 0 5px rgba(0,255,239,.65); }
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.28} }

/* Status label */
.status-text {
  font-size: 12px; font-weight: 500; letter-spacing: 0.1px;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  color: #00FFEF;
}
.status-text.rec { color: #FF7030; }
.status-text.trx { color: rgba(255,135,55,.88); }
</style>
</head>
<body>

<div id="idle-view">
  <div class="aura"></div>
  <svg class="logo-svg" viewBox="0 0 200 200" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="g" x1="15" y1="185" x2="185" y2="15"
                      gradientUnits="userSpaceOnUse">
        <stop offset="0%"   stop-color="#00FFEF"/>
        <stop offset="100%" stop-color="#FF6200"/>
      </linearGradient>
    </defs>
    <circle cx="100" cy="100" r="69"
            fill="none" stroke="url(#g)" stroke-width="32"
            stroke-dasharray="361.3 72.3"/>
    <rect x="100" y="84" width="85" height="32" fill="url(#g)"/>
  </svg>
</div>

<div id="status-view">
  <div class="waveform" id="waveform">
    <div class="wbar"></div><div class="wbar"></div>
    <div class="wbar"></div><div class="wbar"></div>
  </div>
  <div class="dot" id="dot"></div>
  <span class="status-text" id="status-text"></span>
</div>

<script>
'use strict';
const idleView   = document.getElementById('idle-view');
const statusView = document.getElementById('status-view');
const waveform   = document.getElementById('waveform');
const dot        = document.getElementById('dot');
const statusText = document.getElementById('status-text');

function setState(state, text) {
  if (state === 'idle') {
    idleView.style.display   = 'flex';
    statusView.style.display = 'none';
    return;
  }

  idleView.style.display   = 'none';
  statusView.style.display = 'flex';
  waveform.style.display   = 'none';
  dot.style.display        = 'block';

  if (state === 'recording') {
    waveform.style.display = 'flex';
    dot.style.display      = 'none';
    statusText.textContent = 'Recording\u2026';
    statusText.className   = 'status-text rec';
  } else if (state === 'transcribing') {
    dot.className          = 'dot transcribing';
    statusText.textContent = 'Transcribing\u2026';
    statusText.className   = 'status-text trx';
  } else if (state === 'done') {
    dot.className = 'dot done';
    const preview = text && text.length > 22
      ? text.slice(0, 22) + '\u2026' : (text || 'Done');
    statusText.textContent = preview;
    statusText.className   = 'status-text';
  } else {
    // 'loading' / 'error' / anything else: show the given message
    dot.className = state === 'loading' ? 'dot transcribing' : 'dot done';
    statusText.textContent = text || state;
    statusText.className   = 'status-text';
  }
}
</script>
</body>
</html>"""


def load_config() -> dict:
    with open(CONFIG_PATH) as f:
        return json.load(f)


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


# ---------------------------------------------------------------------------
# Floating HUD overlay (NSPanel — AppKit / PyObjC via rumps dependency)
# ---------------------------------------------------------------------------

class _OverlayPanel:
    """Borderless, always-on-top pill HUD that mirrors recording state.

    All public methods MUST be called from the main AppKit thread
    (i.e. inside a @rumps.timer callback or __init__).

    Drag: an NSEvent local monitor watches LeftMouseDown / LeftMouseDragged /
    LeftMouseUp events.  On mousedown over this panel the cursor offset from
    the window origin is recorded; each drag event calls setFrameOrigin_ to
    move the panel.  This is the macOS equivalent of the Win32 cursor-tracking
    loop in app_win.py and works regardless of WKWebView internals.
    """

    W, H   = 240, 44
    CORNER = 22          # full pill = H / 2

    def __init__(self, on_click=None) -> None:
        self._on_click = on_click   # called (main thread) on a click without drag
        from AppKit import (
            NSPanel, NSScreen, NSColor,
            NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, NSStatusWindowLevel,
            NSWindowCollectionBehaviorCanJoinAllSpaces,
            NSWindowCollectionBehaviorFullScreenAuxiliary,
            NSWindowCollectionBehaviorStationary,
            NSWindowCollectionBehaviorIgnoresCycle,
        )
        from Foundation import NSMakeRect
        from WebKit import WKWebView, WKWebViewConfiguration

        # Centre-bottom of the main screen (above the Dock)
        screen = NSScreen.mainScreen().visibleFrame()
        x = screen.origin.x + (screen.size.width  - self.W) / 2
        y = screen.origin.y + 108
        rect = NSMakeRect(x, y, self.W, self.H)

        style = NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, NSBackingStoreBuffered, False
        )
        # Status-bar level + these behaviours keep the pill visible on every
        # Space, including other apps' full-screen Spaces.
        panel.setLevel_(NSStatusWindowLevel)
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        panel.setHidesOnDeactivate_(False)
        panel.setFloatingPanel_(True)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setIgnoresMouseEvents_(False)
        self._panel = panel

        # ── Dark pill background via CALayer ──────────────────────────────
        content = panel.contentView()
        content.setWantsLayer_(True)
        layer = content.layer()
        # #0A0D18 at 95 % opacity
        bg = NSColor.colorWithRed_green_blue_alpha_(0.039, 0.051, 0.094, 0.95)
        layer.setBackgroundColor_(bg.CGColor())
        layer.setCornerRadius_(self.CORNER)
        # Turquoise border
        teal_a = NSColor.colorWithRed_green_blue_alpha_(*_TEAL[:3], 0.28)
        layer.setBorderColor_(teal_a.CGColor())
        layer.setBorderWidth_(1.0)

        # ── Single WKWebView — renders all states, enables drag ───────────
        # Transparent background: the CALayer above provides the dark pill.
        wk_cfg  = WKWebViewConfiguration.alloc().init()
        wk_view = WKWebView.alloc().initWithFrame_configuration_(
            NSMakeRect(0, 0, self.W, self.H), wk_cfg
        )
        wk_view.setOpaque_(False)
        wk_view.setBackgroundColor_(NSColor.clearColor())
        wk_view.loadHTMLString_baseURL_(_PILL_HTML_MAC, None)
        content.addSubview_(wk_view)
        self._wk_view = wk_view

        panel.orderFrontRegardless()
        self._setup_drag()

    # ── Drag via NSEvent local monitor ────────────────────────────────────

    def _setup_drag(self) -> None:
        """Install NSEvent local monitors to drag the pill anywhere on screen.

        mouseDown over this panel records the grab-point offset.
        mouseDragged calls setFrameOrigin_ each event — smooth, no lag.
        mouseUp clears the drag state.

        Monitor objects are kept in self._monitors to prevent GC.
        """
        from AppKit import NSEvent
        from Foundation import NSMakePoint

        NSLeftMouseDownMask    = 1 << 1   # 2
        NSLeftMouseDraggedMask = 1 << 6   # 64
        NSLeftMouseUpMask      = 1 << 2   # 4

        panel = self._panel
        drag: dict = {'active': False, 'cx': 0.0, 'cy': 0.0,
                      'ox': 0.0, 'oy': 0.0}

        def _down(event):
            # Only start drag when the click is on our pill panel.
            if event.windowNumber() != panel.windowNumber():
                return event
            loc   = NSEvent.mouseLocation()
            frame = panel.frame()
            drag['active'] = True
            drag['cx'] = loc.x;  drag['cy'] = loc.y
            drag['ox'] = frame.origin.x;  drag['oy'] = frame.origin.y
            return event

        def _dragged(event):
            if not drag['active']:
                return event
            loc = NSEvent.mouseLocation()
            panel.setFrameOrigin_(NSMakePoint(
                drag['ox'] + loc.x - drag['cx'],
                drag['oy'] + loc.y - drag['cy'],
            ))
            return event

        def _up(event):
            if drag['active'] and self._on_click is not None:
                loc = NSEvent.mouseLocation()
                if abs(loc.x - drag['cx']) < 4 and abs(loc.y - drag['cy']) < 4:
                    try:
                        self._on_click()
                    except Exception:
                        log.exception("Pill click handler failed")
            drag['active'] = False
            return event

        # Store references — addLocalMonitor returns an opaque monitor object
        # that must stay alive for the callbacks to fire.
        self._monitors = [
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSLeftMouseDownMask, _down),
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSLeftMouseDraggedMask, _dragged),
            NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
                NSLeftMouseUpMask, _up),
        ]

    # ── Public interface (main thread only) ───────────────────────────────

    def show(self, state: str, text: str = "") -> None:
        try:
            js = f"setState({json.dumps(state)}, {json.dumps(text)})"
            self._wk_view.evaluateJavaScript_completionHandler_(js, None)
        except Exception:
            pass
        self._panel.orderFrontRegardless()

    def ensure_visible(self) -> None:
        """Re-show the pill if it is not on the current Space (main thread)."""
        if not self._panel.isOnActiveSpace() or not self._panel.isVisible():
            self._panel.orderFrontRegardless()


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

_MODIFIER_LABELS = {"alt": "⌥", "ctrl": "⌃", "shift": "⇧", "cmd": "⌘"}

_MENU_TITLES = {        # menu bar text next to the icon, per state
    "loading":      "…",
    "recording":    "🔴",
    "transcribing": "⏳",
}


def _hotkey_label(cfg: dict) -> str:
    mods = cfg.get("hotkey_modifier", "alt").split("+")
    return "".join(_MODIFIER_LABELS.get(m.strip().lower(), m) for m in mods) + \
        cfg.get("hotkey_key", "s").upper()


class GabaMicApp(rumps.App):
    """Menu bar app.

    Threading rules:
      * Hotkey / click / model-loading work runs in daemon threads.
      * Those threads NEVER touch AppKit (title, menu, HUD).  They post
        ``(state, text)`` to ``self._ui`` and the main-thread timer
        ``_ui_tick`` applies it.
      * ``self._state`` (loading → idle → recording → transcribing → idle)
        is guarded by ``self._lock`` so overlapping hotkey presses / clicks
        can never start a second stream or a second transcription.
    """

    def __init__(self) -> None:
        icon = str(_ICON_PATH) if _ICON_PATH.exists() else None
        super().__init__("GabaMic", icon=icon, template=False, quit_button=None)

        cfg = load_config()
        self._cfg = cfg
        log.info("Config: %s (%s)", CONFIG_PATH, cfg)

        self._lock  = threading.Lock()
        self._state = "loading"
        self._ui: queue.Queue = queue.Queue()
        self._hide_at: float | None = None
        self._last_perm_ok: bool | None = None
        self._last_click = 0.0

        self._recorder = AudioRecorder(
            sample_rate           = cfg.get("sample_rate", 16000),
            silence_rms_threshold = cfg.get("silence_rms_threshold", 0.01),
            min_recording_seconds = cfg.get("min_recording_seconds", 0.5),
        )
        self._transcriber: Transcriber | None = None
        self._injector = TextInjector()

        # Language cycle
        current_lang     = cfg.get("language")
        self._lang_index = next(
            (i for i, (code, _) in enumerate(LANGUAGE_CYCLE) if code == current_lang),
            0,
        )

        # Menu
        self._status_item = rumps.MenuItem("Status: Loading model…", callback=None)
        self._hotkey_item = rumps.MenuItem(
            f"Hold {_hotkey_label(cfg)} or click the pill to dictate", callback=None
        )
        self._perm_item = rumps.MenuItem(
            "⚠️ Grant permissions… (Accessibility + Input Monitoring)",
            callback=_open_privacy_settings,
        )
        self._lang_item = rumps.MenuItem(
            f"Language: {LANGUAGE_CYCLE[self._lang_index][1]}",
            callback=self._cycle_language,
        )
        self.menu = [
            self._status_item,
            self._hotkey_item,
            self._perm_item,
            None,
            self._lang_item,
            rumps.MenuItem("Open log file", callback=self._open_log),
            None,
            rumps.MenuItem("Quit GabaMic", callback=lambda _: rumps.quit_application()),
        ]

        # Floating HUD (created on main thread — AppKit requires this)
        try:
            self._overlay: _OverlayPanel | None = _OverlayPanel(on_click=self._on_pill_click)
        except Exception:
            log.exception("Could not create HUD overlay")
            self._overlay = None   # graceful fallback when no display
        self._post("loading", "Loading model…")

        # Ask macOS for Input Monitoring / Accessibility if not granted yet
        _request_permissions()

        # Hotkey listener (own thread + CFRunLoop; retries until permitted)
        self._hotkey = MacHotkeyListener(
            on_start=self._on_hotkey_start,
            on_stop=self._on_hotkey_stop,
            modifier=cfg.get("hotkey_modifier", "alt"),
            key=cfg.get("hotkey_key", "s"),
        )
        self._hotkey.start()

        # Load + warm up Whisper without blocking the menu bar
        threading.Thread(target=self._load_model, name="ModelLoader", daemon=True).start()

    # ------------------------------------------------------------------
    # Model loading
    # ------------------------------------------------------------------

    def _load_model(self) -> None:
        cfg = self._cfg
        try:
            t0 = time.monotonic()
            transcriber = Transcriber(
                model_size   = cfg.get("model_size", "base"),
                device       = cfg.get("device", "cpu"),
                compute_type = cfg.get("compute_type", "int8"),
                language     = cfg.get("language"),
                candidate_languages = cfg.get("auto_languages", ["en", "es"]),
            )
            transcriber.language = LANGUAGE_CYCLE[self._lang_index][0]
            self._post("loading", "Warming up…")
            transcriber.transcribe(np.zeros(16000, dtype=np.float32))
            log.info("Model ready in %.1fs", time.monotonic() - t0)
        except Exception:
            log.exception("Failed to load Whisper model")
            self._post("error", "Model failed — see log")
            return
        with self._lock:
            self._transcriber = transcriber
            self._state = "idle"
        self._post("idle")

    # ------------------------------------------------------------------
    # Recording state machine (called from daemon threads)
    # ------------------------------------------------------------------

    def _begin_recording(self) -> None:
        with self._lock:
            if self._state != "idle":
                log.info("Start ignored (state=%s)", self._state)
                return
            try:
                self._recorder.start()
            except Exception:
                log.exception("Could not open microphone")
                self._post("error", "Mic error — see log")
                return
            self._state = "recording"
        log.info("Recording started")
        self._post("recording")

    def _finish_recording(self) -> None:
        with self._lock:
            if self._state != "recording":
                return
            self._state = "transcribing"
        try:
            audio = self._recorder.stop()
            log.info("Recording stopped: %.2fs of audio", len(audio) / 16000)
            if len(audio) == 0:
                self._post("idle")
                return
            self._post("transcribing")
            text = self._transcriber.transcribe(audio)
            log.info("Transcribed %d chars", len(text))
            if text:
                self._injector.inject(text)
                self._post("done", text)
            else:
                self._post("idle")
        except Exception:
            log.exception("Recording/transcription failed")
            self._post("error", "Error — see log")
        finally:
            with self._lock:
                self._state = "idle"

    def _on_hotkey_start(self) -> None:
        self._begin_recording()

    def _on_hotkey_stop(self) -> None:
        self._finish_recording()

    def _on_pill_click(self) -> None:
        """Main thread → hand off so AppKit is never blocked."""
        now = time.monotonic()
        if now - self._last_click < 0.35:   # one click can arrive twice
            return
        self._last_click = now
        def toggle() -> None:
            if self._state == "recording":
                self._finish_recording()
            else:
                self._begin_recording()
        threading.Thread(target=toggle, daemon=True).start()

    # ------------------------------------------------------------------
    # UI (main thread only)
    # ------------------------------------------------------------------

    def _post(self, state: str, text: str = "") -> None:
        """Thread-safe: queue a UI update for the main-thread timer."""
        self._ui.put((state, text))

    def _apply(self, state: str, text: str) -> None:
        self.title = _MENU_TITLES.get(state)
        label = {
            "loading": text or "Loading…", "idle": "Idle", "recording": "Recording",
            "transcribing": "Transcribing", "done": "Idle", "error": text or "Error",
        }.get(state, state)
        self._status_item.title = f"Status: {label}"
        if self._overlay is not None:
            self._overlay.show(state, text)
        self._hide_at = (time.monotonic() + (2.5 if state == "done" else 4.0)) \
            if state in ("done", "error") else None

    @rumps.timer(0.1)
    def _ui_tick(self, _sender) -> None:
        try:
            while True:
                state, text = self._ui.get_nowait()
                self._apply(state, text)
        except queue.Empty:
            pass

        if self._hide_at is not None and time.monotonic() >= self._hide_at:
            self._hide_at = None
            if self._overlay is not None:
                self._overlay.show("idle", "")

    @rumps.timer(2.0)
    def _perm_tick(self, _sender) -> None:
        if self._overlay is not None:
            try:
                self._overlay.ensure_visible()
            except Exception:
                log.exception("ensure_visible failed")
        ok = self._hotkey.tap_ok and _permissions_ok()
        if ok != self._last_perm_ok:
            self._last_perm_ok = ok
            self._perm_item.hidden = ok
            if not ok:
                log.warning("Missing permission: hotkey tap=%s, post events=%s",
                            self._hotkey.tap_ok, _permissions_ok())

    # ------------------------------------------------------------------
    # Menu actions
    # ------------------------------------------------------------------

    def _open_log(self, _sender) -> None:
        import subprocess
        subprocess.Popen(["open", str(LOG_PATH)])

    def _cycle_language(self, _sender) -> None:
        self._lang_index       = (self._lang_index + 1) % len(LANGUAGE_CYCLE)
        code, label            = LANGUAGE_CYCLE[self._lang_index]
        self._lang_item.title  = f"Language: {label}"
        if self._transcriber is not None:
            self._transcriber.language = code

        try:
            cfg = load_config()
            cfg["language"] = code
            save_config(cfg)
        except Exception:
            log.exception("Could not save language to %s", CONFIG_PATH)


if __name__ == "__main__":
    # Required for PyInstaller + multiprocessing on macOS (spawn start method).
    # Without this, launching the .app spawns infinite new instances.
    import multiprocessing
    multiprocessing.freeze_support()
    _setup_logging()
    log.info("GabaMic starting (frozen=%s, python=%s)", _FROZEN, sys.version.split()[0])
    GabaMicApp().run()
