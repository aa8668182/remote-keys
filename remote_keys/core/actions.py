"""Execute mapped actions."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def launch_command(target: str, platform: str = sys.platform) -> list[str] | None:
    """Command line that opens `target` without a shell; None means os.startfile."""
    if platform == "win32":
        return None
    if platform == "darwin":
        return ["open", target] if "/" in target or "://" in target else ["open", "-a", target]
    if target.endswith(".desktop"):
        if shutil.which("gio"):
            return ["gio", "launch", target]
        return ["gtk-launch", Path(target).name]
    path = os.path.expanduser(target)
    if os.path.isfile(path) and os.access(path, os.X_OK):
        return [path]
    if "/" not in target and shutil.which(target):
        return [shutil.which(target)]
    return ["xdg-open", path]


def launch(target: str):
    cmd = launch_command(target)
    if cmd is None:
        os.startfile(target)  # type: ignore[attr-defined]
        return
    env = dict(os.environ)
    # Do not leak the bundled runtime's library path into launched apps.
    if getattr(sys, "frozen", False):
        orig = env.pop("LD_LIBRARY_PATH_ORIG", None)
        env.pop("LD_LIBRARY_PATH", None)
        if orig:
            env["LD_LIBRARY_PATH"] = orig
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, env=env,
                     cwd=os.path.expanduser("~"))


class ActionRunner:
    def __init__(self, backend, switch_profile, launcher=launch):
        self.backend = backend
        self.switch_profile = switch_profile
        self.launcher = launcher
        self.toggles: dict[tuple, int] = {}

    def run(self, action: dict, slot: tuple = ()):
        t = action["type"]
        if t == "key":
            self.backend.send_keys(list(action["keys"]))
        elif t == "scroll":
            self.backend.scroll(action.get("dx", 0), action.get("dy", 0))
        elif t == "launch":
            self.launcher(action["target"])
        elif t == "profile":
            self.switch_profile(action.get("target", "next"))
        elif t == "alternate":
            i = self.toggles.get(slot, 0)
            self.toggles[slot] = 1 - i
            self.run(action["actions"][i], slot)
