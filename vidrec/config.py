"""The only code that reads config files. load() returns frozen values; nothing else sees INI."""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from .api import Capture, Replay, VidctlError

CONF_DIR = Path(os.environ.get("VIDCTL_CONF")    # e.g. VIDCTL_CONF=. to run from the repo
                or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "vidctl")

class ConfigError(VidctlError): ...

@dataclass(frozen=True)
class Stream:
    capture: Capture
    url: str
    viewer: str | None = None            # receiving end (e.g. mpv on the viewer); lifetime tied to the stream

@dataclass(frozen=True)
class Config:
    video_root: Path
    backend: str
    clip_secs: int
    date_fmt: str
    embed_title: bool
    notify: bool
    default_stream: str
    record: Capture
    replay: Replay
    camera: Capture | None
    rules: tuple[tuple[str, str], ...]   # (glob, subdir), first match wins
    streams: dict[str, Stream] = field(default_factory=dict)
    broken_streams: dict[str, str] = field(default_factory=dict)   # name -> error, reported on use

def _read(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=(";",))
    if not cp.read(path):
        raise ConfigError(f"missing {path}")
    return cp

def _get(cp: configparser.ConfigParser, sec: str, key: str, conv=str, default=...):
    where = f"[{sec}] {key}"

    if not cp.has_option(sec, key):
        if default is ...:
            raise ConfigError(f"{where}: required")
        return default

    raw = cp.get(sec, key).strip()

    try:
        if conv is bool:
            return cp.getboolean(sec, key)
        if conv is tuple:
            return tuple(x.strip() for x in raw.split(",") if x.strip())
        return conv(raw)
    except ValueError as e:
        raise ConfigError(f"{where}: {e}") from None

# Capture fields readable from a section, with their parsers
_CAPTURE_KEYS = {"fps": int, "codec": str, "bitrate_kbps": int, "container": str,
                 "audio": tuple, "encoder": str, "resolution": str}

_STREAM_KEYS = {"url", "viewer"}         # [stream] keys that aren't capture settings

def _capture_overrides(cp, sec: str) -> dict:
    out = {k: _get(cp, sec, k, conv) for k, conv in _CAPTURE_KEYS.items() if cp.has_option(sec, k)}

    if "resolution" in out:
        out["resolution"] = out["resolution"] or None

    # any other key is a named backend setting; the backend validates it (Backend.map_opt).
    # Always set, so a stream never inherits [record]'s extras.
    out["opts"] = tuple((k, v.strip()) for k, v in cp.items(sec)
                        if k not in _CAPTURE_KEYS and k not in _STREAM_KEYS)

    return out

def _rules(path: Path) -> tuple[tuple[str, str], ...]:
    if not path.exists():
        return ()

    rules = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            pat, _, sub = line.partition("=")
            rules.append((pat.strip(), sub.strip()))
    return tuple(rules)

def _stream(path: Path, record: Capture) -> Stream:
    cp = _read(path)
    url = os.path.expandvars(_get(cp, "stream", "url"))

    if "$" in url:
        raise ConfigError(f"{path.name}: url uses an unset variable: {url}")

    return Stream(
        capture=replace(record, **_capture_overrides(cp, "stream")),   # unset keys inherit [record]
        url=url,
        viewer=_get(cp, "stream", "viewer", default="") or None,
    )

def load(session: str, conf_dir: Path = CONF_DIR) -> Config:
    cp = _read(conf_dir / "vidctl.conf")

    root = _get(cp, "vidctl", "video_root")
    if root.startswith("<DRIVE>"):
        raise ConfigError(f"set [vidctl] video_root in {conf_dir / 'vidctl.conf'}")

    for k in ("fps", "codec", "bitrate_kbps", "container"):
        _get(cp, "record", k)            # required: fail naming the key, not with a TypeError

    record = Capture(source=_get(cp, "monitor", session), **_capture_overrides(cp, "record"))

    cam_dev = _get(cp, "camera", "device", default="")
    camera = None

    if cam_dev:
        camera = replace(record, source=cam_dev, audio=(), resolution=None,
                         fps=_get(cp, "camera", "fps", int, 30),
                         bitrate_kbps=_get(cp, "camera", "bitrate_kbps", int, 8000))

    streams = {}
    broken = {}
    for p in sorted((conf_dir / "streams").glob("*.conf")):
        try:
            streams[p.stem] = _stream(p, record)
        except ConfigError as e:         # one bad target must not break recording
            broken[p.stem] = str(e)

    return Config(
        video_root=Path(root).expanduser(),
        backend=_get(cp, "vidctl", "backend", default="gsr"),
        clip_secs=_get(cp, "vidctl", "clip_secs", int, 120),
        date_fmt=_get(cp, "vidctl", "date_fmt", default="%Y-%m-%d_%H-%M-%S"),
        embed_title=_get(cp, "vidctl", "embed_title", bool, True),
        notify=_get(cp, "vidctl", "notify", bool, True),
        default_stream=_get(cp, "vidctl", "stream", default="mediamtx"),
        record=record,
        replay=Replay(secs=_get(cp, "replay", "secs", int, 300),
                      storage=_get(cp, "replay", "storage", default="ram")),
        camera=camera,
        rules=_rules(conf_dir / "rules"),
        streams=streams,
        broken_streams=broken,
    )
