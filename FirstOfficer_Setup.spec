# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['C:/NAWAZ SAYYAD/ADROIT SDVC/PROJECTS/First Officer/installer/setup_wizard.py'],
    pathex=[],
    binaries=[],
    datas=[('C:/NAWAZ SAYYAD/ADROIT SDVC/PROJECTS/First Officer/build/FirstOfficerPayload.zip', '.')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['customtkinter', 'numpy', 'google', 'SimConnect', 'sounddevice'],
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
    name='FirstOfficer_Setup',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
