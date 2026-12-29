import sys

from .base import Backend, Check, DeviceInfo, FakeBackend


def create_backend(settings=None) -> Backend:
    if sys.platform.startswith("linux"):
        from .linux import LinuxBackend
        return LinuxBackend(settings)
    if sys.platform == "win32":
        from .windows import WindowsBackend
        return WindowsBackend(settings)
    if sys.platform == "darwin":
        from .macos import MacBackend
        return MacBackend(settings)
    raise RuntimeError(f"不支持的系统: {sys.platform}")
