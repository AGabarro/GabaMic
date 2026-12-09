# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for GabaMic macOS .app bundle.

Build (on macOS, with the venv active — or just run build_macos.sh):
    pip install pyinstaller pyinstaller-hooks-contrib
    pyinstaller build_macos.spec --noconfirm

Output: dist/GabaMic.app

The Whisper speech model is NOT bundled.
It downloads on first launch (~150 MB) and is cached in ~/.cache/huggingface.
All subsequent launches work fully offline.

Note: the bundle is NOT code-signed.  macOS Gatekeeper will show a warning on
first open — right-click -> Open to bypass it.  To suppress the warning
permanently, the user can run:
    xattr -cr dist/GabaMic.app
after building.
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules

# ── Seed the lists that Analysis() will extend ───────────────────────────────
datas = [
    # Ship config.json inside the bundle so the app can find it at runtime.
    # app.py resolves CONFIG_PATH as pathlib.Path(__file__).parent / "config.json"
    # which in frozen mode is _MEIPASS/config.json — exactly where "." places it.
    ("config.json", "."),
    # Include the gabamic package explicitly (belt-and-suspenders)
    ("gabamic", "gabamic"),
    # Icon PNG — referenced at runtime by app.py for the menu bar
    ("GabaMic.png", "."),
]
binaries = []
hiddenimports = []

# ── collect_all() grabs every binary, data file, and sub-import ──────────────
for _pkg in (
    "ctranslate2",       # CTranslate2 engine
    "faster_whisper",    # faster-whisper Python wrappers
    "tokenizers",        # HuggingFace tokenizers (Rust extension)
    "sounddevice",       # PortAudio bindings
    "rumps",             # macOS menu bar framework
):
    _d, _b, _h = collect_all(_pkg)
    datas        += _d
    binaries     += _b
    hiddenimports += _h

# huggingface_hub is used by faster-whisper to download the model on first run
hiddenimports += collect_submodules("huggingface_hub")

# pynput loads its macOS backend dynamically — name it explicitly
hiddenimports += [
    "pynput.keyboard._darwin",
    "pynput.mouse._darwin",
]

# AppKit / Foundation / WebKit are provided by macOS system frameworks;
# list them as hidden imports so PyInstaller resolves their stubs correctly.
hiddenimports += [
    "AppKit",
    "Foundation",
    "WebKit",
    "objc",
    "Quartz",        # CGEventTap hotkey (gabamic/hotkey_mac.py) + Cmd+V paste
    "HIServices",    # Accessibility permission check / prompt
]

# ── Analysis ──────────────────────────────────────────────────────────────────
block_cipher = None

a = Analysis(
    ["app.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Windows-only — never present on macOS
        "webview",
        "pynput.keyboard._win32",
        "pynput.mouse._win32",
        # Heavy libs not used by GabaMic
        "tkinter",
        "matplotlib",
        "scipy",
        "PIL",
        "cv2",
        "pandas",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GabaMic",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    # windowed=True: no terminal window; errors surfaced via rumps/AppKit dialogs
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="GabaMic.icns",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="GabaMic",
)

# ── .app bundle ───────────────────────────────────────────────────────────────
app = BUNDLE(
    coll,
    name="GabaMic.app",
    icon="GabaMic.icns",
    bundle_identifier="com.gabarro.gabamic",
    info_plist={
        "CFBundleName":                  "GabaMic",
        "CFBundleDisplayName":           "GabaMic",
        "CFBundleIdentifier":            "com.gabarro.gabamic",
        "CFBundleVersion":               "1.0.0",
        "CFBundleShortVersionString":    "1.0.0",
        # Hide from Dock and app switcher — this is a menu bar app
        "LSUIElement":                   True,
        # Privacy usage descriptions (required by macOS for mic + AppleScript)
        "NSMicrophoneUsageDescription":  "GabaMic needs microphone access to record your voice.",
        "NSAppleEventsUsageDescription": "GabaMic uses AppleScript to paste transcribed text.",
    },
)
