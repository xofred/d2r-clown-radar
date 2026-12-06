# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller single-file (`--onefile --windowed`) spec for D2R-ClownRadar."""

from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_submodules,
    copy_metadata,
)

SPEC_ROOT = Path(SPECPATH).resolve()
ICON_PATH = SPEC_ROOT / "build" / "icon.ico"

datas = [
    (str(SPEC_ROOT / "config.example.json"), "."),
    (str(SPEC_ROOT / "rules.md"), "."),
]
binaries = []
hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtNetwork",
    "pygame._sdl2",
    "pygame._sdl2.controller",
    "pygame._sdl2.touch",
]

# Collect official google-genai SDK, pygame SDL2 binaries, pynput OS backends, mss, and TLS certs
for pkg_all in ("google.genai", "pygame"):
    d, b, h = collect_all(pkg_all)
    datas.extend(d)
    binaries.extend(b)
    hiddenimports.extend(h)

for pkg_sub in ("pynput", "mss"):
    hiddenimports.extend(collect_submodules(pkg_sub))

datas.extend(collect_data_files("certifi"))

for dist_meta in ("google-genai", "pydantic"):
    try:
        datas.extend(copy_metadata(dist_meta))
    except Exception:
        pass

# Exclude unused heavy Qt modules (WebEngine / QML / 3D / Multimedia / PDF) to keep .exe compact & fast
EXCLUDED_MODULES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.Qt3DInput",
    "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation",
    "PySide6.Qt3DExtras",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtSql",
    "PySide6.QtDesigner",
    "PySide6.QtTest",
    "tkinter",
]

a = Analysis(
    [str(SPEC_ROOT / "src" / "main.py")],
    pathex=[str(SPEC_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="D2R-ClownRadar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # Disable UPX to avoid Windows Defender false-positives on packed PyInstaller binaries
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # Equivalent to --windowed (no black console window on Windows)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON_PATH) if ICON_PATH.exists() else None,
)
