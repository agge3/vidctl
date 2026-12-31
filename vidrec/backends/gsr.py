"""gpu-screen-recorder backend: the only code that knows gsr exists.

One gsr process holds the replay buffer (and continuous recording, via -ro);
the camera and each stream are separate gsr processes. Control is gsr's -ipc socket.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .. import proc
from ..logger import logger
from ..api import Backend, BackendError, CameraError, Capture, Recording, Replay
from ..sock import Socket, SocketError

# gsr names regular recordings (-ro) Video_<date>.<ext>; saved replays are Replay_<date>.<ext>
_REC_PREFIX = "Video_"
_REC_DATE = "%Y-%m-%d_%H-%M-%S"

def _ipc(sock: Socket, name: str, data: object = None) -> str:
    """One gsr IPC request (a JSON line); returns the reply's data (e.g. a saved file path)."""
    req = json.dumps({"id": 1, "name": name, "data": data})

    try:
        reply = json.loads(sock.request(req))
    except (SocketError, ValueError) as e:
        raise BackendError(f"{name}: {e}") from None

    if reply.get("result") != "ok":
        raise BackendError(f"{name}: {reply.get('data') or 'no reply'}")

    return str(reply.get("data") or "")

# named setting -> gsr flag; the core Capture fields go through the same table
_FLAGS = {
    "fps": "-f", "codec": "-k", "bitrate_kbps": "-q", "container": "-c", "encoder": "-encoder",
    "resolution": "-s", "keyint": "-keyint", "tune": "-tune", "color_range": "-cr",
    "low_power": "-low-power", "cursor": "-cursor", "framerate_mode": "-fm",
    "audio_codec": "-ac", "audio_bitrate": "-ab",
}

class GsrBackend(Backend):
    def map_opt(self, key: str, value: str) -> list[str]:
        if key not in _FLAGS:
            raise BackendError(f"gsr: unsupported setting {key!r} (have: {', '.join(_FLAGS)})")

        return [_FLAGS[key], value]

    def _args(self, cap: Capture) -> list[str]:
        a = ["gpu-screen-recorder", "-w", cap.source, "-bm", "cbr", "-v", "no"]
        core = {"fps": cap.fps, "codec": cap.codec, "bitrate_kbps": cap.bitrate_kbps,
                "container": cap.container, "encoder": cap.encoder, "resolution": cap.resolution}

        for k, v in [*core.items(), *cap.opts]:
            if v is not None:
                a += self.map_opt(k, str(v))

        for src in cap.audio:                        # a list, not key=value: one -a per track
            a += ["-a", src]

        return a

    def __init__(self, run: Path, stage: Path) -> None:
        super().__init__(run, stage)
        self.sock = Socket(run / "screen.sock")
        self.name = "screen"
        self.log = run / "screen.log"

        self.cam_sock = Socket(run / "cam.sock")
        self.cam_name = "cam"
        self.cam_log = run / "cam.log"

    # replay buffer
    def on(self, cap: Capture, replay: Replay) -> None:
        self.sock.remove()

        # not held open by anyone: left behind by a recorder that died mid-recording
        for f in self.stage.glob(f"{_REC_PREFIX}*"):
            if f.suffix != ".ts":
                logger.warning("partial recording from an interrupted session: %s", f)
        proc.spawn(self.name, self._args(cap) + ["-r", str(replay.secs), "-replay-storage", replay.storage,
                                                 "-o", str(self.stage), "-ro", str(self.stage),
                                                 "-ipc", str(self.sock), "-write-first-frame-ts", "yes"],
                   self.log)

        if not self.sock.wait():
            proc.stop(self.name)
            raise BackendError(f"replay recorder failed to start; {proc.tail(self.log)}")

        logger.debug("replay recorder up: %s, %ss in %s", cap.source, replay.secs, replay.storage)

    def off(self) -> None:
        try:
            _ipc(self.sock, "stop")      # replay mode: stops without saving
            proc.stop(self.name)
        except BackendError as e:        # no answer: it's hung or already gone
            logger.warning("replay recorder didn't answer stop (%s), signalling it", e)
            proc.stop(self.name)

        self.sock.remove()

    def running(self) -> bool:
        if proc.alive(self.name):
            return self.sock.exists()

        return False

    def recording(self) -> Recording | None:
        files = [f for f in proc.open_files(self.name, self.stage) if f.name.startswith(_REC_PREFIX)]

        if not files:
            return None

        path = files[0]
        started = time.mktime(time.strptime(path.stem[len(_REC_PREFIX):], _REC_DATE))
        return Recording(path, started)

    def clip(self, secs: int) -> Path:
        return Path(_ipc(self.sock, "save-replay", {"seconds": secs}))

    # continuous recording
    def rec_start(self, cam: Capture | None) -> None:
        _ipc(self.sock, "start-replay-recording")

        if cam is None:
            return

        self.cam_sock.remove()
        out = self.stage / f"cam_{time.strftime('%Y%m%d-%H%M%S')}.{cam.container}"
        # camera never outlives the screen recorder
        proc.spawn(self.cam_name, self._args(cam) + ["-o", str(out), "-ipc", str(self.cam_sock),
                                                     "-write-first-frame-ts", "yes"],
                   self.cam_log, follows=self.name)

        if not self.cam_sock.wait():
            proc.stop(self.cam_name)
            raise CameraError(f"camera failed to start; {proc.tail(self.cam_log)}")

        logger.debug("camera recording: %s -> %s", cam.source, out)

    def rec_stop(self) -> tuple[Path, Path | None]:
        cam = None

        # not running: no camera this recording, or it died (the supervisor logged why)
        if proc.alive(self.cam_name):
            try:
                cam = Path(_ipc(self.cam_sock, "stop"))
            except BackendError as e:
                logger.error("camera didn't save its recording: %s; %s", e, proc.tail(self.cam_log))
            proc.stop(self.cam_name)
            self.cam_sock.remove()

        screen = Path(_ipc(self.sock, "stop-replay-recording"))
        return screen, cam

    # streams
    def stream_start(self, name: str, cap: Capture, url: str, tie: str | None = None) -> None:
        sproc = f"stream-{name}"
        slog = self.run / f"stream-{name}.log"

        proc.spawn(sproc, self._args(cap) + ["-o", url], slog, tie=tie)
        time.sleep(1)                    # gsr exits quickly on a bad URL/codec

        if not proc.alive(sproc):
            raise BackendError(f"stream {name} failed to start; {proc.tail(slog)}")

        logger.debug("stream %s sending to %s", name, url)

    def stream_stop(self, name: str) -> None:
        proc.stop(f"stream-{name}")

    def streams(self) -> list[str]:
        return [n[len("stream-"):] for n in proc.names("stream-")]
