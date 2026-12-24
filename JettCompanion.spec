# PyInstaller onedir: replaceable Qt DLLs, no extraction on every launch.
from pathlib import Path
import os
root=Path(SPECPATH)
src=root/'src'
data=[(str(src/'pets/jett'),'pets/jett'),
      (str(src/'engine/jett_persona.json'),'engine'),
      (str(src/'jett.ico'),'.'),
      (str(src/'THIRD_PARTY_NOTICES.txt'),'.'),
      (str(src/'licenses'),'licenses')]
a=Analysis([str(src/'release_entry.py')],pathex=[str(src)],binaries=[],datas=data,
           hiddenimports=['PySide6.QtTest','PySide6.QtNetwork'],
           hookspath=[],hooksconfig={},runtime_hooks=[],
           excludes=['PyQt5','PyQt6','PySide2','tkinter','numpy','PIL','matplotlib','pytest','pip','setuptools'],
           noarchive=False,optimize=0)
for destination,source,kind in a.binaries:
    if 'codex-runtimes' in source.lower():
        raise RuntimeError('Unrelated developer-tool DLL collected: '+destination)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='JettCompanion',debug=False,
        bootloader_ignore_signals=False,strip=False,upx=False,console=bool(os.environ.get('JETT_BUILD_CONSOLE')),
        icon=str(src/'jett.ico'),version=str(root/'version_info.txt'),
        uac_admin=False,uac_uiaccess=False,disable_windowed_traceback=False)
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='JettCompanion')
