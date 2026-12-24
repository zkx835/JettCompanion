"""Optional Windows integration. Only called after the user changes the setting."""
import os
import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "JettCompanion"


def set_autostart(enabled, root, pet_dir):
    if os.name != "nt":
        raise OSError("开机自启目前仅支持 Windows")
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            previous = winreg.QueryValueEx(key, VALUE_NAME)
        except FileNotFoundError:
            previous = None
        if enabled:
            if getattr(sys,'frozen',False):
                command=subprocess.list2cmdline([sys.executable,'--pet-dir',str(pet_dir)])
            else:
                pythonw = Path(sys.executable).with_name("pythonw.exe")
                if not pythonw.exists():
                    raise OSError("未找到无控制台 Python 运行时")
                command = subprocess.list2cmdline([str(pythonw), str(Path(root) / "launch.py"),
                                                 "--pet-dir", str(pet_dir)])
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
        elif previous is not None:
            winreg.DeleteValue(key, VALUE_NAME)
    return previous


def restore_autostart(previous):
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_WRITE) as key:
        if previous is not None:
            winreg.SetValueEx(key, VALUE_NAME, 0, previous[1], previous[0])
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
