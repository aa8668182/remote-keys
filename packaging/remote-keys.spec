# PyInstaller spec: pyinstaller packaging/remote-keys.spec
import sys
from pathlib import Path

root = Path(SPECPATH).parent
backend = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
extra = {"windows": ["win32api"], "macos": ["macapi"]}.get(backend, [])
hidden = [f"remote_keys.backends.{m}" for m in [backend, *extra]]

a = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root)],
    datas=[(str(root / "remote_keys" / "data" / "*.json"), "remote_keys/data")],
    hiddenimports=hidden,
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtOpenGL", "PySide6.QtPdf"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="RemoteKeys",
          console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="RemoteKeys", upx=False)
if sys.platform == "darwin":
    app = BUNDLE(coll, name="RemoteKeys.app", bundle_identifier="io.github.remotekeys",
                 info_plist={"NSHighResolutionCapable": True, "LSMinimumSystemVersion": "12.0"})
