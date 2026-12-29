"""Start RemoteKeys when the user logs in."""
from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.remotekeys"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--hidden"]
    exe = sys.executable
    if sys.platform == "win32" and exe.lower().endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"
    launcher = Path(__file__).resolve().parent.parent / "packaging" / "launcher.py"
    if launcher.exists():
        return [exe, str(launcher), "--hidden"]
    return [exe, "-m", "remote_keys", "--hidden"]


def _file() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "autostart" / "remote-keys.desktop"


def is_enabled() -> bool:
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, "RemoteKeys")
            return True
        except OSError:
            return False
    return _file().exists()


def set_enabled(on: bool):
    cmd = command()
    if sys.platform == "win32":
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, "RemoteKeys", 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
            elif is_enabled():
                winreg.DeleteValue(k, "RemoteKeys")
        return
    f = _file()
    if not on:
        f.unlink(missing_ok=True)
        return
    f.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        f.write_bytes(plistlib.dumps({"Label": LABEL, "ProgramArguments": cmd, "RunAtLoad": True}))
    else:
        quoted = " ".join('"' + c.replace("\\", "\\\\").replace('"', '\\"') + '"' if shlex.quote(c) != c else c
                          for c in cmd)
        f.write_text(f"[Desktop Entry]\nType=Application\nName=RemoteKeys\nExec={quoted}\n"
                     "Terminal=false\nX-GNOME-Autostart-enabled=true\n", "utf-8")
