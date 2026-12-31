"""Processes vidctl starts, owned by the supervisor (supervisor.py). Each call is one request to it.

The supervisor is their parent and holds them by name, so nothing is looked up by pid and nothing
goes stale. They outlive the vidctl call that started them, not the supervisor.
"""
from __future__ import annotations

import fcntl
import os
import re
import shlex
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path

from .api import VidctlError
from .logger import logger
from .sock import Socket, SocketError

TAIL_LINES = 20                          # how much of a child's log to show when it fails
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

class SupervisorError(VidctlError): ...

class Verb(StrEnum):
    SPAWN = "spawn"
    STOP = "stop"
    ALIVE = "alive"
    LIST = "list"
    FILES = "files"

def socket_path() -> Path:
    return Path(os.environ["XDG_RUNTIME_DIR"]) / "vidctl" / "supervisor.sock"

@contextmanager
def lock(path: Path) -> Iterator[None]:
    """Serialize vidctl calls (hotkey presses and hooks) on one lock file."""
    with open(path, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield

def tail(logf: Path, n: int = TAIL_LINES) -> str:
    """Last `n` meaningful lines of a child's log: ANSI stripped, progress spam collapsed."""
    try:
        text = _ANSI.sub("", logf.read_text(errors="replace"))
    except OSError:
        return f"(no log at {logf})"

    lines: list[str] = []
    for line in (l.strip() for l in text.replace("\r", "\n").splitlines()):
        if not line:
            continue
        if lines and re.sub(r"[\d.:-]+", "#", line) == re.sub(r"[\d.:-]+", "#", lines[-1]):
            lines[-1] = line             # e.g. mpv's "AV: 00:00:03 ..." status: keep only the latest
        else:
            lines.append(line)

    if not lines:
        return f"({logf} is empty)"

    out = "\n".join(f"    {l}" for l in lines[-n:])
    return f"last {min(n, len(lines))} lines of {logf}:\n{out}"

def _call(verb: Verb, *fields: str) -> list[str]:
    """One request; returns the reply's lines, or raises with the supervisor's error."""
    try:
        status, *reply = Socket(socket_path()).call([verb, *fields])
    except SocketError as e:
        raise SupervisorError(f"supervisor not reachable (is it running?): {e}") from None

    if status != "ok":
        raise SupervisorError(f"{verb}: {' '.join(reply)}")

    return reply

def spawn(name: str, args: list[str], logf: Path, follows: str | None = None, tie: str | None = None,
          hook: list[str] | None = None) -> None:
    """Start `args` as `name`, in the caller's environment (its session: display, D-Bus, audio).

    follows: stop this process when that one exits (camera follows the screen recorder)
    tie: follows in both directions (a stream and its viewer)
    hook: run when it exits without a `stop` from vidctl
    """
    env = [f"{k}={v}" for k, v in os.environ.items()]

    _call(Verb.SPAWN, name, str(logf), follows or "", tie or "", shlex.join(hook or []), shlex.join(args), *env)
    logger.trace("spawned %s [log %s]: %s", name, logf, shlex.join(args))

def alive(name: str) -> bool:
    return _call(Verb.ALIVE, name) == ["yes"]

def stop(name: str, timeout: float = 10.0) -> None:
    """SIGINT (recorders finalize their file), SIGKILL after `timeout`. Not running: nothing to do."""
    _call(Verb.STOP, name, str(timeout))

def names(prefix: str) -> list[str]:
    """Running processes whose name starts with `prefix`."""
    return _call(Verb.LIST, prefix)

def open_files(name: str, under: Path) -> list[Path]:
    """Files directly under `under` that the process holds open."""
    return [Path(f) for f in _call(Verb.FILES, name, str(under))]
