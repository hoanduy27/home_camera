from datetime import datetime

import cv2
import numpy as np
import pytest

from conftest import make_frame
from ipcam.frames import Frame


def test_jpeg_round_trips():
    image = np.full((48, 64, 3), 200, np.uint8)
    data = make_frame(image=image).jpeg(quality=90)
    assert data.startswith(b"\xff\xd8")
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == image.shape
    assert abs(int(decoded.mean()) - 200) <= 2


def test_with_motion_returns_updated_copy():
    frame = make_frame()
    moved = frame.with_motion(0.3, moving=True)
    assert (moved.motion, moved.moving) == (0.3, True)
    assert (frame.motion, frame.moving) == (0.0, False)
    assert moved.image is frame.image


def test_rejects_naive_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        Frame(
            camera="c",
            image=np.zeros((2, 2, 3), np.uint8),
            time=datetime(2026, 1, 1),  # noqa: DTZ001 - testing the guard
            monotonic=0.0,
        )
