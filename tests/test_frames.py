import gc
from datetime import datetime

import cv2
import numpy as np
import pytest

from conftest import make_frame
from ipcam.annotations import MOTION, Motion
from ipcam.frames import Frame, Key


def test_jpeg_round_trips():
    image = np.full((48, 64, 3), 200, np.uint8)
    data = make_frame(image=image).jpeg(quality=90)
    assert data.startswith(b"\xff\xd8")
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == image.shape
    assert abs(int(decoded.mean()) - 200) <= 2


def test_annotations_are_typed_and_read_only():
    frame = make_frame(moving=None)
    assert MOTION not in frame
    assert frame.get(MOTION) is None
    assert frame.get(MOTION, "default") == "default"
    with pytest.raises(KeyError, match="no 'motion' annotation"):
        frame[MOTION]
    moved = frame.with_annotations({MOTION: Motion(0.3, moving=True)})
    assert moved[MOTION] == Motion(0.3, moving=True)
    assert MOTION not in frame  # the original is unchanged
    assert moved.image is frame.image
    with pytest.raises(TypeError):
        moved.annotations[MOTION] = Motion(0.0, moving=False)  # type: ignore[index]


def test_annotations_cannot_be_replaced():
    frame = make_frame(moving=True)
    with pytest.raises(ValueError, match="already has annotation"):
        frame.with_annotations({MOTION: Motion(0.0, moving=False)})


def test_annotation_values_are_type_checked():
    with pytest.raises(TypeError, match="'motion' must be Motion, got float"):
        make_frame(moving=None).with_annotations({MOTION: 0.5})


def test_key_names_are_unique_while_alive():
    key = Key("test.unique", int, doc="a test key")
    assert repr(key) == "Key('test.unique', int)"
    with pytest.raises(ValueError, match="already defined"):
        Key("test.unique", str)
    with pytest.raises(ValueError, match="must not be empty"):
        Key("", int)
    assert key.check(3) == 3


def test_key_name_is_freed_when_unused():
    Key("test.freed", int)
    gc.collect()
    assert Key("test.freed", int).name == "test.freed"


def test_rejects_naive_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        Frame(
            camera="c",
            image=np.zeros((2, 2, 3), np.uint8),
            time=datetime(2026, 1, 1),  # noqa: DTZ001 - testing the guard
            monotonic=0.0,
        )
