# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_submodules

datas = [('src\\ui\\index.html', 'ui'), ('src\\ui\\skins.css', 'ui'), ('src\\ui\\skins-data.js', 'ui')]
binaries = []
hiddenimports = ['sounddevice', 'numpy', 'pycaw', 'pycaw.pycaw', 'comtypes', 'comtypes.client', 'comtypes.stream', 'win32api', 'win32con', 'win32gui', 'pywintypes', 'webview', 'webview.platforms.winforms', 'webview.platforms.edgechromium', 'clr']
datas += collect_data_files('comtypes')
binaries += collect_dynamic_libs('comtypes')
hiddenimports += collect_submodules('pycaw')
hiddenimports += collect_submodules('comtypes')


a = Analysis(
    ['src\\main.py'],
    pathex=['src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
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
    name='TweeterKeeper',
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
    icon='src\\assets\\TweeterKeeper.ico',
    manifest='src\\tweeter_keeper_dpi_v2.manifest',
)
