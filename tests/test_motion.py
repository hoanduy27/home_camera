import numpy as np
import pytest

from ipcam.motion import GREY_LEVELS, MIN_WIDTH, MotionDetector

SHAPE = (240, 320, 3)


def scene(value: int = 30) -> np.ndarray:
    return np.full(SHAPE, value, np.uint8)


def with_person(base: np.ndarray, x: int = 100) -> np.ndarray:
    image = base.copy()
    image[60:200, x : x + 60] = 220  # a bright figure-sized block
    return image


def test_first_frame_has_no_motion():
    assert MotionDetector().update(scene()) == 0.0


def test_static_scene_has_no_motion():
    detector = MotionDetector()
    detector.update(scene())
    assert detector.update(scene()) == 0.0


def test_person_entering_is_motion():
    detector = MotionDetector()
    detector.update(scene())
    ratio = detector.update(with_person(scene()))
    assert ratio > 0.05
    assert detector.is_moving(ratio)


def test_small_noise_below_threshold_is_ignored():
    detector = MotionDetector(threshold=25)
    detector.update(scene(30))
    rng = np.random.default_rng(0)
    noisy = np.clip(scene(30).astype(int) + rng.integers(-10, 11, SHAPE), 0, 255).astype(np.uint8)
    ratio = detector.update(noisy)
    assert not detector.is_moving(ratio)


def test_background_adapts_to_a_lasting_change():
    detector = MotionDetector(learning_rate=0.5)
    detector.update(scene(30))
    first = detector.update(scene(120))
    for _ in range(20):
        last = detector.update(scene(120))
    assert first > 0.9
    assert last == 0.0


def test_grayscale_input_is_supported():
    detector = MotionDetector()
    detector.update(np.zeros((240, 320), np.uint8))
    gray_person = np.zeros((240, 320), np.uint8)
    gray_person[60:200, 100:160] = 220
    assert detector.update(gray_person) > 0.05


def test_aspect_ratio_change_restarts_background():
    detector = MotionDetector()
    detector.update(scene())  # 4:3
    assert detector.update(np.full((320, 320, 3), 200, np.uint8)) == 0.0  # 1:1, new background


def test_same_aspect_ratio_at_other_resolution_is_compared():
    detector = MotionDetector()
    detector.update(scene(30))  # 320x240
    double = np.full((480, 640, 3), 30, np.uint8)  # same 4:3 scene at twice the size
    assert detector.update(double) == 0.0
    double[120:400, 200:320] = 220
    assert detector.update(double) > 0.05


def test_reset_forgets_background():
    detector = MotionDetector()
    detector.update(scene(30))
    detector.reset()
    assert detector.update(scene(200)) == 0.0


@pytest.mark.parametrize("blur", [0, 1])
def test_blur_can_be_disabled(blur):
    detector = MotionDetector(blur=blur)
    detector.update(scene())
    assert detector.update(with_person(scene())) > 0.05


def test_even_blur_is_rounded_up_to_odd():
    assert MotionDetector(blur=4).blur == 5


def test_is_moving_uses_min_area():
    detector = MotionDetector(min_area=0.1)
    assert not detector.is_moving(0.099)
    assert detector.is_moving(0.1)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"threshold": 0}, "threshold"),
        ({"threshold": GREY_LEVELS}, "threshold"),
        ({"min_area": 0}, "min_area"),
        ({"min_area": 1.5}, "min_area"),
        ({"width": MIN_WIDTH - 1}, "width"),
        ({"learning_rate": 0}, "learning_rate"),
        ({"learning_rate": 2}, "learning_rate"),
    ],
)
def test_rejects_invalid_settings(kwargs, message):
    with pytest.raises(ValueError, match=message):
        MotionDetector(**kwargs)
