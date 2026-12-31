"""vidctl commands. Uses only the Backend and Session interfaces and the loaded Config."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import time
from fnmatch import fnmatchcase
from functools import wraps
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from . import proc
from .api import Backend, BackendError, CameraError, Session, VidctlError, Window
from .config import Config, ConfigError
from .logger import logger

def requires_running(f):
    @wraps(f)
    def wrapper(self: App, *args, **kwargs):
        if not self.backend.running():
            raise VidctlError("replay buffer is off (vidctl on)")
        return f(self, *args, **kwargs)
    return wrapper

def slug(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:60].strip("_") or "untitled"

class App:
    def __init__(self, cfg: Config, backend: Backend, session: Session, run: Path) -> None:
        self.cfg = cfg
        self.backend = backend
        self.session = session
        self.run = run

    def notify(self, msg: str) -> None:
        if self.cfg.notify and shutil.which("notify-send"):
            subprocess.run(["notify-send", "-a", "vidctl", msg.splitlines()[0]], check=False)

    def _timestamp(self) -> str:
        return time.strftime(self.cfg.date_fmt)

    def route(self, win: Window) -> str:
        for pat, sub in self.cfg.rules:
            p = pat.lower()
            if fnmatchcase(win.cls.lower(), p) or fnmatchcase(win.title.lower(), p):
                logger.debug("route %r / %r -> %s (rule %s)", win.cls, win.title, sub, pat)
                return sub
        logger.debug("route %r / %r -> misc (no rule matched)", win.cls, win.title)
        return "misc"

    # xxx clean up this function/logic, messy and unorganized
    @staticmethod
    def _tag(f: Path, win: Window) -> bool:
        """Write title + window class into f's metadata. MKV: in place, instant. Else: full remux."""
        if f.suffix == ".mkv" and shutil.which("mkvpropedit"):
            logger.debug("tagging %s in place (mkvpropedit)", f.name)
            tags = ("<Tags><Tag><Simple><Name>COMMENT</Name>"
                    f"<String>{xml_escape(win.cls)}</String></Simple></Tag></Tags>")
            with tempfile.NamedTemporaryFile("w", suffix=".xml") as x:
                x.write(tags)
                x.flush()
                return subprocess.run(
                    ["mkvpropedit", "--quiet", str(f), "--edit", "info", "--set", f"title={win.title}",
                     "--tags", f"global:{x.name}"], check=False).returncode == 0
        tmp = f.with_name(f".tag-{f.name}")          # remux copies every byte: slow for long files
        logger.debug("tagging %s by remux (ffmpeg; no mkvpropedit or not mkv)", f.name)
        ok = subprocess.run(
            ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(f), "-map", "0",
             "-c", "copy", "-metadata", f"title={win.title}", "-metadata", f"comment={win.cls}",
             str(tmp)], check=False).returncode == 0
        if ok:
            tmp.replace(f)
        else:
            tmp.unlink(missing_ok=True)
        return ok

    # xxx cleanup
    def save(self, src: Path, win: Window, timestamp: str, suffix: str) -> Path:
        if not src.is_file():
            raise BackendError(f"missing output: {src}")
        d = self.cfg.video_root / self.route(win)
        d.mkdir(parents=True, exist_ok=True)
        stem = f"{timestamp}_{slug(win.title)}{suffix}"
        dst = d / f"{stem}{src.suffix}"
        n = 1
        while dst.exists():                          # same second + title: keep both
            n += 1
            dst = d / f"{stem}-{n}{src.suffix}"
        src.replace(dst)                             # same filesystem: instant rename
        if self.cfg.embed_title and not self._tag(dst, win):
            logger.warning("could not write title metadata to %s (the file itself is fine)", dst)
        for ts in (src.with_name(src.name + ".ts"), src.with_suffix(".ts")):   # cam-sync sidecar
            if ts.is_file():
                ts.replace(dst.with_name(dst.name + ".ts"))
                break

        msg = f"saved {dst.relative_to(self.cfg.video_root)}"
        logger.info(msg)
        self.notify(msg)

        print(dst)                                   # the result: plain, so `f=$(vidctl clip)` works
        return dst

    def on(self) -> None:
        if self.backend.running():
            print("already on")
            return

        self.backend.on(self.cfg.record, self.cfg.replay)

        msg = f"replay buffer on ({self.cfg.record.source}, last {self.cfg.replay.secs} s)"
        logger.info(msg)
        self.notify(msg)

    @requires_running
    def off(self) -> None:
        if self.backend.recording():
            self._rec_stop()
        self.backend.off()

        msg = "replay buffer off"
        logger.info(msg)
        self.notify(msg)

    @requires_running
    def clip(self, argv) -> None:
        secs = self.cfg.clip_secs

        if argv and argv[0]:
            err_str = "clip: seconds must be a positive integer"
            try:
                secs = int(argv[0])
            except Exception as e:
                raise VidctlError(f"EXCEPTION: {e}")
            if secs <=0:
                raise VidctlError(f"{err_str}")

        win = self.session.active_window()
        timestamp = self._timestamp()

        logger.info("saving the last %d s (%s)", secs, win.title)
        self.save(self.backend.clip(secs), win, timestamp, "_clip")

    @requires_running
    def rec(self) -> None:
        if self.backend.recording():
            self._rec_stop()
        else:
            self._rec_start()

    def _rec_start(self) -> None:
        win = self.session.active_window()

        try:
            self.backend.rec_start(self.cfg.camera)
        except CameraError as e:         # screen is recording; carry on without the camera
            msg = f"recording without camera: {e}"
            logger.warning(msg)
            self.notify(msg)

        msg = f"recording: {win.title}"
        logger.info(msg)
        self.notify(msg)

    def _rec_stop(self) -> None:
        rec = self.backend.recording()
        win = self.session.active_window()
        timestamp = time.strftime(self.cfg.date_fmt, time.localtime(rec.started))

        screen, cam = self.backend.rec_stop()
        logger.info("recording stopped (started %s)", timestamp)

        self.save(screen, win, timestamp, "")
        if cam:
            self.save(cam, win, timestamp, "_cam")

    @requires_running
    def stream(self, argv) -> None:
        name = self.cfg.default_stream

        if argv and argv[0]:
            name = argv[0]

        viewer = f"viewer-{name}"
        vlog = self.run / f"viewer-{name}.log"

        if name in self.backend.streams():
            proc.stop(viewer)
            self.backend.stream_stop(name)

            msg = f"stream {name} off"
            logger.info(msg)
            self.notify(msg)
            return

        if name in self.cfg.broken_streams:
            raise ConfigError(self.cfg.broken_streams[name])
        if name not in self.cfg.streams:
            raise ConfigError(f"no stream target {name!r} (have: {', '.join(self.cfg.streams) or 'none'})")

        st = self.cfg.streams[name]
        if st.viewer:
            # if the viewer exits without `vidctl stream` stopping it, the supervisor runs `vidctl _watch NAME`
            proc.spawn(viewer, ["sh", "-c", st.viewer], vlog,
                       hook=[sys.executable, str(Path(sys.argv[0]).resolve()), "_watch", name])
        try:
            self.backend.stream_start(name, st.capture, st.url, tie=viewer if st.viewer else None)   # waits ~1 s for gsr to fail fast
            if st.viewer and not proc.alive(viewer):
                raise BackendError(f"viewer for {name} exited right away; {proc.tail(vlog)}")
        except BackendError:
            self.backend.stream_stop(name)
            proc.stop(viewer)
            raise

        msg = f"streaming to {name}: {st.url}"
        logger.info(msg)
        self.notify(msg)

    def watch_stream(self, argv) -> None:
        """The supervisor's hook (`vidctl _watch NAME`): the stream and viewer are already stopped by their tie."""
        if not argv or not argv[0]:
            raise VidctlError("_watch: stream name required")

        name = argv[0]

        msg = f"stream {name} ended (details in the log)"
        logger.warning(msg)
        self.notify(msg)

    def status(self) -> None:
        rec = self.backend.recording()

        if not self.backend.running():
            print("replay: off")
        elif rec:
            print(f"replay: on, recording since {time.strftime(self.cfg.date_fmt, time.localtime(rec.started))}")
        else:
            print("replay: on")
        for name in self.backend.streams():
            print(f"stream: {name}")
