# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all

datas = [('C:/NAWAZ SAYYAD/ADROIT SDVC/PROJECTS/First Officer/build/agent_vault.bin', '.'), ('C:/NAWAZ SAYYAD/ADROIT SDVC/PROJECTS/First Officer/assets/first_officer.ico', 'assets'), ('C:/Users/Admin/AppData/Local/Programs/Python/Python314/Lib/site-packages/certifi/cacert.pem', 'certifi')]
binaries = [('C:/Users/Admin/AppData/Local/Programs/Python/Python314/Lib/site-packages/SimConnect/SimConnect.dll', 'SimConnect')]
hiddenimports = []
datas += collect_data_files('_sounddevice_data')
binaries += collect_dynamic_libs('_sounddevice_data')
hiddenimports += collect_submodules('SimConnect')
tmp_ret = collect_all('webview')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('pythonnet')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('clr_loader')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['C:/NAWAZ SAYYAD/ADROIT SDVC/PROJECTS/First Officer/build/vault_boot.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['voice_agent', 'sim', 'ui', 'main', 'tkinter', 'customtkinter', 'numpy', 'google.genai.tests', 'IPython', 'traitlets', 'jedi', 'parso', 'zmq', 'pygments', 'rich', 'matplotlib', 'scipy', 'pandas', 'pytest'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FirstOfficer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['C:/NAWAZ SAYYAD/ADROIT SDVC/PROJECTS/First Officer/assets/first_officer.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='FirstOfficer',
)
