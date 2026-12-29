"""Diagnostic report with device addresses removed."""
from __future__ import annotations

import platform
import re
from pathlib import Path

from .. import __version__

_MAC = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{2}([:_-])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}(?![0-9a-f])")
_MAC_PLAIN = re.compile(r"(?i)(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])")


def redact(text: str) -> str:
    text = _MAC.sub("<addr>", text)
    text = _MAC_PLAIN.sub("<addr>", text)
    return text.replace(str(Path.home()), "~")


def report(engine) -> str:
    with engine.lock:
        cfg = engine.config
        lines = [f"RemoteKeys {__version__}", f"OS: {platform.platform()}",
                 f"Python: {platform.python_version()}", f"Backend: {engine.backend.name}",
                 f"Paused: {engine.paused}", "", "[Checks]"]
        for c in engine.backend.checks():
            lines.append(f"{'OK ' if c.ok else 'ERR'} {c.title} {c.detail}")
        lines += ["", "[Devices]"]
        for d in engine.devices:
            if d.captured or engine.definition_for(d):
                lines.append(f"{d.name} [{d.hwid}] captured={d.captured} {d.mode} {d.error}")
        lines.append(f"other input devices: {sum(1 for d in engine.devices if not engine.definition_for(d))}")
        lines += ["", "[Config]", f"profiles={len(cfg.profiles)} custom_devices={len(cfg.devices)}",
                  f"definition={engine.current_def.id}",
                  f"double_ms={cfg.settings.double_ms} long_ms={cfg.settings.long_ms}",
                  "", "[Recent gestures]", *engine.recent]
    return redact("\n".join(lines) + "\n")
