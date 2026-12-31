"""The two interfaces vidctl is built on, plus the plain values passed through them.

app.py talks only to Backend and Session. Concrete implementations live in
sessions.py and backends/<name>.py; nothing else knows which one is in use.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

class VidctlError(Exception):
    """Expected failure: reported to the user, no traceback."""

class BackendError(VidctlError): ...

class CameraError(BackendError):
    """Camera failed, but screen recording is running."""

class SessionError(VidctlError): ...

@dataclass(frozen=True)
class Window:
    cls: str
    title: str

@dataclass(frozen=True)
class Capture:
    """What to grab and how to encode it. `source` is a monitor name or a camera device."""
    source: str
    fps: int
    codec: str
    bitrate_kbps: int
    container: str
    audio: tuple[str, ...] = ()
    encoder: str = "gpu"                 # gpu | cpu
    resolution: str | None = None        # WxH; None = native
    opts: tuple[tuple[str, str], ...] = ()   # other named settings from the conf; see Backend.map_opt

@dataclass(frozen=True)
class Replay:
    secs: int
    storage: str                         # ram | disk

@dataclass(frozen=True)
class Recording:
    path: Path
    started: float                       # epoch seconds

class Session(ABC):
    """The desktop session: which monitor key applies, and what has focus."""

    name: str                            # key into [monitor] in vidctl.conf

    @abstractmethod
    def active_window(self) -> Window: ...

class Backend(ABC):
    """A recorder. Its processes are owned by the supervisor (proc.py); sockets and logs live under `run`."""

    def __init__(self, run: Path, stage: Path) -> None:
        self.run = run                   # $XDG_RUNTIME_DIR/vidctl: sockets, logs
        self.stage = stage               # raw output lands here before app.save()

    # always-on replay buffer
    @abstractmethod
    def on(self, cap: Capture, replay: Replay) -> None: ...
    @abstractmethod
    def off(self) -> None: ...
    @abstractmethod
    def running(self) -> bool: ...
    @abstractmethod
    def clip(self, secs: int) -> Path: ...

    # continuous recording on top of the buffer (camera optional)
    @abstractmethod
    def rec_start(self, cam: Capture | None) -> None: ...
    @abstractmethod
    def rec_stop(self) -> tuple[Path, Path | None]: ...       # (screen, cam)
    @abstractmethod
    def recording(self) -> Recording | None: ...             # in-progress recording, or None

    # live streams, independent of the buffer
    # tie: a process (e.g. the viewer) the stream lives and dies with
    @abstractmethod
    def stream_start(self, name: str, cap: Capture, url: str, tie: str | None = None) -> None: ...
    @abstractmethod
    def stream_stop(self, name: str) -> None: ...
    @abstractmethod
    def streams(self) -> list[str]: ...

    # settings translation: conf names (gsr's vocabulary) -> this backend's arguments
    @abstractmethod
    def map_opt(self, key: str, value: str) -> list[str]:
        """Translate one named setting (e.g. keyint = 1). Raise BackendError if unsupported."""
