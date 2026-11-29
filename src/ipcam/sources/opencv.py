"""OpenCV/FFmpeg frame source for RTSP/HTTP streams and video files."""

import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np

from ipcam.frames import Frame
from ipcam.sources.base import FrameSource, SourceError, sources

logger = logging.getLogger(__name__)

_FFMPEG_OPTIONS = "OPENCV_FFMPEG_CAPTURE_OPTIONS"


class Capture(Protocol):
    """The subset of ``cv2.VideoCapture`` used here (lets tests inject fakes)."""

    def isOpened(self) -> bool: ...  # noqa: N802, D102 - OpenCV's API
    def read(self) -> tuple[bool, np.ndarray | None]: ...  # noqa: D102
    def get(self, prop: int) -> float: ...  # noqa: D102
    def release(self) -> None: ...  # noqa: D102


def _open_capture(url: str, open_timeout_s: float, read_timeout_s: float) -> Capture:
    params = [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
        int(open_timeout_s * 1000),
        cv2.CAP_PROP_READ_TIMEOUT_MSEC,
        int(read_timeout_s * 1000),
    ]
    return cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)


def _utc_now() -> datetime:
    return datetime.now(UTC)


@sources.register("opencv")
class OpenCVSource(FrameSource):
    """Decode a stream or file with OpenCV's FFmpeg backend.

    Live streams are read by a background thread that keeps only the newest
    frame, so slow analysis never builds up latency. Files are read in order
    and stamped with their media time, so replays are deterministic.
    """

    def __init__(  # noqa: PLR0913 - wiring plus keyword-only options from config
        self,
        *,
        camera: str,
        url: str,
        transport: str = "tcp",
        open_timeout_s: float = 10.0,
        read_timeout_s: float = 10.0,
        live: bool | None = None,
        capture_factory: Callable[[str], Capture] | None = None,
        now: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Open *url* for *camera*. ``live`` defaults to "not an existing file path"."""
        self.camera = camera
        self._live = live if live is not None else not Path(url).is_file()
        self._now = now
        self._monotonic = monotonic
        if transport not in {"tcp", "udp"}:
            msg = "transport must be 'tcp' or 'udp'"
            raise ValueError(msg)
        # FFmpeg reads this process-wide at open time; TCP is far more reliable on Wi-Fi.
        os.environ[_FFMPEG_OPTIONS] = f"rtsp_transport;{transport}"
        factory = capture_factory or (lambda u: _open_capture(u, open_timeout_s, read_timeout_s))
        self._capture = factory(url)
        if not self._capture.isOpened():
            self._capture.release()
            msg = f"cannot open stream for camera {camera!r}"
            raise SourceError(msg)

        self._cond = threading.Condition()
        self._latest: Frame | None = None
        self._seq = 0
        self._returned_seq = 0
        self._error: str | None = None
        self._closed = False
        self._file_start = now()
        self._thread: threading.Thread | None = None
        if self._live:
            self._thread = threading.Thread(
                target=self._grab_loop, name=f"grab-{camera}", daemon=True
            )
            self._thread.start()

    # ------------------------------------------------------------------ live
    def _grab_loop(self) -> None:
        while not self._closed:
            ok, image = self._capture.read()
            if self._closed:
                break
            with self._cond:
                if not ok or image is None:
                    self._error = f"stream for camera {self.camera!r} ended or timed out"
                    self._cond.notify_all()
                    return
                self._latest = Frame(
                    camera=self.camera, image=image, time=self._now(), monotonic=self._monotonic()
                )
                self._seq += 1
                self._cond.notify_all()

    def _read_live(self, timeout: float) -> Frame | None:
        with self._cond:
            self._cond.wait_for(
                lambda: self._seq > self._returned_seq or self._error or self._closed,
                timeout=timeout,
            )
            if self._seq > self._returned_seq and self._latest is not None:
                self._returned_seq = self._seq
                return self._latest
            if self._error:
                raise SourceError(self._error)
            if self._closed:
                msg = "source closed"
                raise SourceError(msg)
            return None

    # ------------------------------------------------------------------ file
    def _read_file(self) -> Frame:
        ok, image = self._capture.read()
        if not ok or image is None:
            msg = f"end of video for camera {self.camera!r}"
            raise SourceError(msg)
        position_s = self._capture.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        return Frame(
            camera=self.camera,
            image=image,
            time=self._file_start + timedelta(seconds=position_s),
            monotonic=position_s,
        )

    def read(self, timeout: float) -> Frame | None:
        """See :meth:`FrameSource.read`."""
        return self._read_live(timeout) if self._live else self._read_file()

    def close(self) -> None:
        """Stop the grabber thread and release the capture."""
        if self._closed:
            return
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._capture.release()

    @property
    def info(self) -> dict[str, Any]:
        """Stream properties reported by the decoder."""
        return {
            "width": int(self._capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(self._capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "fps": self._capture.get(cv2.CAP_PROP_FPS),
            "live": self._live,
        }
