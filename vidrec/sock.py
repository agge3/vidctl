"""Unix domain sockets that carry one newline-terminated message per request and per reply.

Consumers get a data path (send a line, get a line back). Connection handling stays here.
"""
from __future__ import annotations

import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

from .api import VidctlError

class SocketError(VidctlError): ...

class Socket:
    def __init__(self, path: Path) -> None:
        self.path = path

    def __str__(self) -> str:
        return str(self.path)

    def exists(self) -> bool:
        return self.path.exists()

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)

    def wait(self, timeout: float = 5.0) -> bool:
        """Block until the server has created the socket."""
        deadline = time.monotonic() + timeout

        while not self.exists():
            if time.monotonic() > deadline:
                return False
            time.sleep(0.1)

        return True

    def request(self, line: str) -> str:
        """Send one line, block until the reply line arrives (e.g. gsr replies once a save is written)."""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.connect(str(self.path))
                s.sendall((line + "\n").encode())
                reply = s.makefile("r", encoding="utf-8").readline()
        except OSError as e:
            raise SocketError(f"{self.path}: {e}") from None

        if not reply:
            raise SocketError(f"{self.path}: closed without a reply")

        return reply.rstrip("\n")

    def listen(self) -> socket.socket:
        """Server side: bind the path (replacing a stale one); select on it, then accept()."""
        self.remove()
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(self.path))
        s.listen()
        return s

    @staticmethod
    @contextmanager
    def accept(listener: socket.socket) -> Iterator[tuple[list[str], TextIO]]:
        """Server side: the request's fields in; whatever is written to the file is the reply."""
        conn, _ = listener.accept()
        # a client that never finishes its request can't stall the server
        conn.settimeout(5.0)

        with conn:
            with conn.makefile("rb") as f:
                fields = f.read().decode(errors="surrogateescape").split("\0")
            with conn.makefile("w", encoding="utf-8", errors="surrogateescape") as out:
                yield fields, out

    def call(self, fields: list[str]) -> list[str]:
        """Send NUL-separated fields (any text but NUL: argv, environment), read reply lines until the server closes."""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.connect(str(self.path))
                s.sendall("\0".join(fields).encode(errors="surrogateescape"))
                s.shutdown(socket.SHUT_WR)
                reply = s.makefile("r", encoding="utf-8", errors="surrogateescape").read().splitlines()
        except OSError as e:
            raise SocketError(f"{self.path}: {e}") from None

        if not reply:
            raise SocketError(f"{self.path}: closed without a reply")

        return reply
