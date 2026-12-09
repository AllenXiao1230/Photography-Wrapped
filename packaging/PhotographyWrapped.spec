# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building double-clickable macOS `Photography Wrapped 2026.app`."""

from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent
MIGRATIONS_DIR = ROOT / "database" / "migrations"

block_cipher = None

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[
        (str(MIGRATIONS_DIR), "database/migrations"),
    ],
    hiddenimports=[
        "photography_wrapped.workers.scan_worker",
        "photography_wrapped.workers.staging_worker",
        "photography_wrapped.workers.immich_worker",
        "photography_wrapped.workers.thumbnail_worker",
        "photography_wrapped.workers.output_worker",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngine",
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQml",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtGraphs",
        "tkinter",
        "pytest",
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
    name="Photography Wrapped 2026",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Photography Wrapped 2026",
)

app = BUNDLE(
    coll,
    name="Photography Wrapped 2026.app",
    icon=None,
    bundle_identifier="local.photographywrapped.2026",
    info_plist={
        "CFBundleName": "Photography Wrapped 2026",
        "CFBundleDisplayName": "Photography Wrapped 2026",
        "CFBundleShortVersionString": "1.1.0",
        "CFBundleVersion": "1.1.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "13.0",
        "NSPrincipalClass": "NSApplication",
    },
)
