"""Session implementations. Every Hyprland/X11 difference lives here."""
from __future__ import annotations

import json
import os
import re
import subprocess

from .api import Session, SessionError, Window

def _out(args: list[str]) -> str:
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout.strip()

def _window(cls: str, title: str) -> Window:
    cls = cls or "desktop"
    return Window(cls, title or cls)

class Hyprland(Session):
    name = "hyprland"

    def active_window(self) -> Window:
        try:
            j = json.loads(_out(["hyprctl", "activewindow", "-j"]) or "{}")
        except (OSError, subprocess.CalledProcessError, ValueError):
            j = {}
        return _window(j.get("class", ""), j.get("title", ""))

class X11(Session):
    name = "x11"

    def active_window(self) -> Window:
        try:
            wid = _out(["xdotool", "getactivewindow"])
            classes = re.findall(r'"([^"]*)"', _out(["xprop", "-id", wid, "WM_CLASS"]))
            return _window(classes[-1] if classes else "", _out(["xdotool", "getwindowname", wid]))
        except (OSError, subprocess.CalledProcessError):
            return _window("", "")

def detect() -> Session:
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return Hyprland()
    if os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        return X11()
    raise SessionError("unsupported session: need Hyprland or X11")
