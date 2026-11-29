import os
import queue
import time
from datetime import UTC, datetime, timedelta

import cv2
import numpy as np
import pytest

from ipcam import testing
from ipcam.sources import SourceError, sources
from ipcam.sources.opencv import OpenCVSource

T0 = datetime(2026, 11, 29, 8, 0, tzinfo=UTC)
WAIT_S = 2.0


def image(value: int) -> np.ndarray:
    return np.full((24, 32, 3), value, np.uint8)


class LiveCapture:
    """Fake live stream: read() blocks until the test pushes a frame (None = stream ends)."""

    def __init__(self, *, opened: bool = True) -> None:
        self.opened = opened
        self.queue: queue.Queue[np.ndarray | None] = queue.Queue()
        self.released = False

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV's API
        return self.opened

    def read(self):
        item = self.queue.get()
        return (False, None) if item is None else (True, item)

    def get(self, prop: int) -> float:
        return {cv2.CAP_PROP_FRAME_WIDTH: 32, cv2.CAP_PROP_FRAME_HEIGHT: 24, cv2.CAP_PROP_FPS: 15}[
            prop
        ]

    def release(self) -> None:
        self.released = True


class FileCapture(LiveCapture):
    """Fake file: frames with media positions; ends after the list."""

    def __init__(self, frames: list[tuple[np.ndarray, float]]) -> None:
        super().__init__()
        self.frames = list(frames)
        self.position_ms = 0.0

    def read(self):
        if not self.frames:
            return False, None
        img, self.position_ms = self.frames.pop(0)
        return True, img

    def get(self, prop: int) -> float:
        return self.position_ms if prop == cv2.CAP_PROP_POS_MSEC else super().get(prop)


def live_source(capture: LiveCapture, **kwargs) -> OpenCVSource:
    ticks = iter(range(1000))
    return OpenCVSource(
        camera="cam",
        url="rtsp://gateway/cam",
        capture_factory=lambda _url: capture,
        now=lambda: T0,
        monotonic=lambda: float(next(ticks)),
        **kwargs,
    )


def wait_for(predicate, timeout: float = WAIT_S) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


@pytest.fixture(autouse=True)
def _restore_ffmpeg_env(monkeypatch):
    monkeypatch.delenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", raising=False)


def test_registered():
    assert "opencv" in sources.names()


def test_open_failure_raises_without_url():
    capture = LiveCapture(opened=False)
    with pytest.raises(SourceError, match="cannot open stream for camera 'cam'") as info:
        live_source(capture)
    assert "rtsp://" not in str(info.value)
    assert capture.released


def ended(capture: LiveCapture) -> LiveCapture:
    capture.queue.put(None)  # let the grabber thread finish so close() returns at once
    return capture


def test_transport_option_sets_ffmpeg_env():
    live_source(ended(LiveCapture()), transport="udp").close()
    assert os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] == "rtsp_transport;udp"
    live_source(ended(LiveCapture())).close()
    assert os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] == "rtsp_transport;tcp"


def test_rejects_unknown_transport():
    with pytest.raises(ValueError, match="transport"):
        live_source(LiveCapture(), transport="http")


def test_live_returns_frames_with_timestamps():
    capture = LiveCapture()
    src = live_source(capture)
    capture.queue.put(image(10))
    frame = src.read(WAIT_S)
    assert frame is not None
    assert frame.camera == "cam"
    assert frame.time == T0
    assert int(frame.image[0, 0, 0]) == 10
    capture.queue.put(None)
    src.close()


def test_live_returns_only_the_newest_frame():
    capture = LiveCapture()
    src = live_source(capture)
    for value in (1, 2, 3):
        capture.queue.put(image(value))
    wait_for(lambda: src._seq == 3)
    frame = src.read(WAIT_S)
    assert int(frame.image[0, 0, 0]) == 3  # frames 1 and 2 were dropped
    assert src.read(0.05) is None  # nothing newer yet
    capture.queue.put(None)
    src.close()


def test_live_read_times_out_with_none():
    capture = LiveCapture()
    src = live_source(capture)
    assert src.read(0.05) is None
    capture.queue.put(None)
    src.close()


def test_live_stream_end_raises_after_last_frame():
    capture = LiveCapture()
    src = live_source(capture)
    capture.queue.put(image(7))
    capture.queue.put(None)
    wait_for(lambda: src._error is not None)
    assert int(src.read(WAIT_S).image[0, 0, 0]) == 7  # the last frame is still delivered
    with pytest.raises(SourceError, match="ended or timed out"):
        src.read(WAIT_S)
    src.close()


def test_read_after_close_raises_and_close_is_idempotent():
    capture = LiveCapture()
    src = live_source(capture)
    capture.queue.put(None)
    src.close()
    src.close()
    assert capture.released
    with pytest.raises(SourceError):
        src.read(0.05)


def test_closing_while_grabbing_does_not_record_an_error():
    capture = LiveCapture()
    src = live_source(capture)
    src._closed = True  # close requested while read() is blocked
    capture.queue.put(image(1))
    src._thread.join(WAIT_S)
    assert src._error is None
    with pytest.raises(SourceError, match="source closed"):
        src.read(0.05)


def test_file_mode_uses_media_time():
    capture = FileCapture([(image(1), 0.0), (image(2), 500.0), (image(3), 1000.0)])
    src = OpenCVSource(
        camera="cam", url="clip.mp4", live=False, capture_factory=lambda _u: capture, now=lambda: T0
    )
    frames = [src.read(0), src.read(0), src.read(0)]
    assert [f.monotonic for f in frames] == [0.0, 0.5, 1.0]
    assert frames[2].time == T0 + timedelta(seconds=1)
    with pytest.raises(SourceError, match="end of video"):
        src.read(0)
    src.close()


def test_info():
    capture = LiveCapture()
    src = live_source(capture)
    assert src.info == {"width": 32, "height": 24, "fps": 15, "live": True}
    capture.queue.put(None)
    src.close()


# ---------------------------------------------------------------- real OpenCV/FFmpeg


def test_real_video_file_is_read_in_order(tmp_path):
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for value in (0, 80, 160, 240):
        writer.write(np.full((48, 64, 3), value, np.uint8))
    writer.release()

    src = OpenCVSource(camera="cam", url=str(path), now=lambda: T0)  # live auto-detected False
    assert src.info["live"] is False
    frames = [src.read(0) for _ in range(4)]
    with pytest.raises(SourceError, match="end of video"):
        src.read(0)
    src.close()
    assert [round(f.monotonic, 1) for f in frames] == [0.0, 0.1, 0.2, 0.3]
    assert [round(f.image.mean() / 80) for f in frames] == [0, 1, 2, 3]  # JPEG-tolerant


def test_real_open_failure(tmp_path):
    with pytest.raises(SourceError, match="cannot open"):
        OpenCVSource(camera="cam", url=str(tmp_path / "missing.mp4"), live=False, open_timeout_s=1)


def test_default_clock_is_timezone_aware_utc():
    capture = FileCapture([(image(1), 0.0)])
    src = OpenCVSource(camera="cam", url="clip.mp4", live=False, capture_factory=lambda _u: capture)
    before = datetime.now(UTC)
    frame = src.read(0)
    assert frame.time.tzinfo is not None
    assert before - timedelta(seconds=5) <= frame.time <= datetime.now(UTC)
    src.close()


# ---------------------------------------------------------------- contract


class TestOpenCVContract(testing.SourceContract):
    component = OpenCVSource
    name = "opencv"
    invalid_options = ({"transport": "quic"},)

    def options(self):
        path = self.tmp_path / "contract.avi"
        if not path.exists():
            writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
            for value in (0, 120, 240):
                writer.write(np.full((48, 64, 3), value, np.uint8))
            writer.release()
        return {"camera": "contract-cam", "url": str(path)}
