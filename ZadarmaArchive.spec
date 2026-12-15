# -*- mode: python ; coding: utf-8 -*-
import sys, certifi
from pathlib import Path
root = Path(SPECPATH)
sys.path.insert(0, str(root))
from portable_support import VERSION
name = "Zadarma Archive"
a = Analysis(
    [str(root/"app.py")], pathex=[str(root)],
    binaries=[],
    datas=[(str(root/"Warsaw.tzif"), "."), (certifi.where(), "."),
           (str(root/"assets"/"icon.png"), "assets")],
    hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[], excludes=[],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name=name,
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=False,
    argv_emulation=False, target_arch=None, codesign_identity=None,
    entitlements_file=None,
    icon=str(root/"assets"/("icon.ico" if sys.platform=="win32" else "icon.icns")),
    version=str(root/"windows_version_info.txt") if sys.platform=="win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=name)
if sys.platform == "darwin":
    app = BUNDLE(coll, name=name+".app", icon=str(root/"assets"/"icon.icns"),
                 bundle_identifier="pl.mad.zadarmaarchive", version=VERSION,
                 info_plist={"CFBundleShortVersionString": VERSION,
                             "CFBundleVersion": VERSION,
                             "NSHighResolutionCapable": True,
                             "NSHumanReadableCopyright": "Zadarma Archive"})
