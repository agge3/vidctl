"""Supervisor: the parent of every process vidctl starts. Init runs it (`vidctl _supervise`).

It holds each child in memory, so nothing is looked up by pid: it learns of an exit the moment
it happens (one pidfd per child in its event loop), reaps it, stops whatever is tied to it, and
runs its hook. vidctl talks to it through proc.py.
"""
from __future__ import annotations

import fcntl
import os
import select
import selectors
import shlex
import signal
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import proc
from .logger import logger
from .proc import Verb
from .sock import Socket

@dataclass
class Child:
    name: str
    popen: subprocess.Popen
    # pidfd: readable once it exits
    fd: int
    logf: Path
    # shlex-joined argv, "" = none
    hook: str
    # the spawning vidctl's environment: the hook runs in the same session
    env: dict[str, str]
    # None: running, or died on its own; "request": vidctl stopped it; "link": what it's tied to exited
    stopped: str | None = None

class Supervisor:
    def __init__(self, run: Path) -> None:
        self.run = run
        self.sel = selectors.DefaultSelector()
        self.children: dict[str, Child] = {}
        # (lead, dep): stop dep when lead exits
        self.links: set[tuple[str, str]] = set()
        self.closing = False

    def serve(self) -> None:
        listener = Socket(proc.socket_path()).listen()
        self.sel.register(listener, selectors.EVENT_READ)

        try:
            while True:
                for key, _ in self.sel.select():
                    if key.data is None:
                        self._request(listener)
                    else:
                        self._exited(key.data)
        finally:
            # nothing vidctl started outlives the supervisor
            self.closing = True
            for name in list(self.children):
                self._stop(name, "request")

    def _request(self, listener: socket.socket) -> None:
        try:
            with Socket.accept(listener) as (fields, out):
                # exits since select() returned: reply from current state, never a stale one
                for key, _ in self.sel.select(0):
                    if key.data is not None:
                        self._exited(key.data)

                try:
                    reply = self._handle(Verb(fields[0]), fields[1:])
                except (ValueError, TypeError, IndexError, OSError) as e:
                    print("error", e, sep="\n", file=out)
                    return
                except Exception:
                    # a bug: keep the traceback, keep supervising
                    logger.critical("supervisor request %s crashed", fields[:2], exc_info=True)
                    print("error", "supervisor bug (see its log)", sep="\n", file=out)
                    return

                print("ok", *reply, sep="\n", file=out)
        except OSError as e:
            logger.warning("vidctl went away mid-request: %s", e)

    def _handle(self, verb: Verb, args: list[str]) -> list[str]:
        match verb:
            case Verb.SPAWN:
                name, logf, follows, tie, hook, cmd, *env = args
                self._spawn(name, Path(logf), follows, tie, hook, cmd, dict(e.split("=", 1) for e in env))
                return []
            case Verb.STOP:
                self._stop(args[0], "request", float(args[1]))
                return []
            case Verb.ALIVE:
                return ["yes" if args[0] in self.children else "no"]
            case Verb.LIST:
                return sorted(n for n in self.children if n.startswith(args[0]))
            case Verb.FILES:
                return self._files(args[0], Path(args[1]))

    def _spawn(self, name: str, logf: Path, follows: str, tie: str, hook: str, cmd: str,
               env: dict[str, str]) -> None:
        if name in self.children:
            raise ValueError(f"{name} is already running")

        # refuse instead of racing: the tie holds from the child's first moment
        for lead in (follows, tie):
            if lead and lead not in self.children:
                raise ValueError(f"{lead} is not running")

        with open(logf, "w") as f:
            p = subprocess.Popen(shlex.split(cmd), stdin=subprocess.DEVNULL, stdout=f,
                                 stderr=subprocess.STDOUT, start_new_session=True, env=env)

        # unreaped until _exited, so this pid can't be reused while we hold it
        fd = os.pidfd_open(p.pid)
        child = Child(name, p, fd, logf, hook, env)
        self.children[name] = child
        self.sel.register(fd, selectors.EVENT_READ, child)

        if follows:
            self.links.add((follows, name))

        if tie:
            self.links |= {(tie, name), (name, tie)}

        logger.debug("spawned %s [pid %d]: %s", name, p.pid, cmd)

    def _stop(self, name: str, why: str, timeout: float = 10.0) -> None:
        child = self.children.get(name)

        if child is None:
            return

        child.stopped = why
        # SIGINT: recorders finalize their file
        os.kill(child.popen.pid, signal.SIGINT)

        if not select.select([child.fd], [], [], timeout)[0]:
            logger.warning("%s ignored SIGINT for %.0f s, killing it", name, timeout)
            os.killpg(child.popen.pid, signal.SIGKILL)
            select.select([child.fd], [], [])

        self._exited(child)

    def _exited(self, child: Child) -> None:
        # stale event: already handled, or the name now belongs to a new child
        if self.children.get(child.name) is not child:
            return

        # clear what it forked (sh -> ssh, helpers); the leader is unreaped, so its group id can't be reused
        try:
            os.killpg(child.popen.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

        rc = child.popen.wait()
        self.sel.unregister(child.fd)
        os.close(child.fd)
        del self.children[child.name]

        if child.stopped is None and rc != 0:
            logger.error("%s exited on its own (status %d); %s", child.name, rc, proc.tail(child.logf))
        else:
            logger.debug("%s exited (status %d)", child.name, rc)

        deps = [dep for lead, dep in self.links if lead == child.name]
        self.links = {link for link in self.links if child.name not in link}
        for dep in deps:
            self._stop(dep, "link")

        if child.hook and child.stopped != "request" and not self.closing:
            self._hook(child)

    def _hook(self, child: Child) -> None:
        name = f"hook-{child.name}"

        try:
            self._spawn(name, self.run / f"{name}.log", "", "", "", child.hook, child.env)
        except (ValueError, OSError) as e:
            logger.error("%s: %s", name, e)

    def _files(self, name: str, under: Path) -> list[str]:
        child = self.children.get(name)

        if child is None:
            return []

        under = under.resolve()
        files = []

        for fd in Path(f"/proc/{child.popen.pid}/fd").glob("*"):
            try:
                target = Path(os.readlink(fd))
            except OSError:
                continue

            if target.parent == under:
                files.append(str(target))

        return files

def serve() -> int:
    """`vidctl _supervise`: init runs it once per user. Blocks until SIGTERM."""
    if not os.environ.get("XDG_RUNTIME_DIR"):
        logger.error("XDG_RUNTIME_DIR is not set")
        return 1

    run = proc.socket_path().parent
    run.mkdir(parents=True, exist_ok=True)

    # one supervisor per user: the kernel drops this lock when we exit, however we exit
    lockf = open(run / "supervisor.lock", "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        logger.error("supervisor already running")
        return 1

    # SIGTERM from init: unwind through Supervisor.serve's finally, which stops every child
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    Supervisor(run).serve()
    return 0
