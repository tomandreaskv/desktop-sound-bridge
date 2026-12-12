# -*- mode: python ; coding: utf-8 -*-
# Bygg med: poetry run pyinstaller DesktopSoundBridge.spec

from PyInstaller.utils.hooks import collect_data_files

a = Analysis(
    ["sonos_gui.py"],
    pathex=[],
    binaries=[],
    # soundcard trenger .h-filene sine ved oppstart.
    datas=[("logo-2.ico", ".")] + collect_data_files("soundcard"),
    hiddenimports=["soundcard.mediafoundation"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="DesktopSoundBridge",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon="logo-2.ico",
)
