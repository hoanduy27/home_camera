import numpy as np
import pytest

from conftest import make_frame
from ipcam import testing
from ipcam.annotations import MOTION, Motion
from ipcam.detectors import DetectorContext, detectors
from ipcam.detectors.motion import GREY_LEVELS, MIN_WIDTH, MotionDetector

SHAPE = (240, 320, 3)
CONTEXT = DetectorContext("cam", "Cam", "motion")


def motion(**kwargs) -> MotionDetector:
    return MotionDetector(CONTEXT, **kwargs)


def scene(value: int = 30) -> np.ndarray:
    return np.full(SHAPE, value, np.uint8)


def with_person(base: np.ndarray, x: int = 100) -> np.ndarray:
    image = base.copy()
    image[60:200, x : x + 60] = 220  # a bright figure-sized block
    return image


def ratio(detector: MotionDetector, image: np.ndarray) -> float:
    return detector.measure(image).ratio


def test_first_frame_has_no_motion():
    assert motion().measure(scene()) == Motion(ratio=0.0, moving=False, mask_bbox=None)


def test_static_scene_has_no_motion():
    detector = motion()
    detector.measure(scene())
    assert detector.measure(scene()) == Motion(ratio=0.0, moving=False, mask_bbox=None)


def test_person_entering_is_motion():
    detector = motion()
    detector.measure(scene())
    result = detector.measure(with_person(scene()))
    assert result.ratio > 0.05
    assert result.moving


def test_small_noise_below_threshold_is_ignored():
    detector = motion(threshold=25)
    detector.measure(scene(30))
    rng = np.random.default_rng(0)
    noisy = np.clip(scene(30).astype(int) + rng.integers(-10, 11, SHAPE), 0, 255).astype(np.uint8)
    assert not detector.measure(noisy).moving


def test_background_adapts_to_a_lasting_change():
    detector = motion(learning_rate=0.5)
    detector.measure(scene(30))
    first = ratio(detector, scene(120))
    for _ in range(20):
        last = ratio(detector, scene(120))
    assert first > 0.9
    assert last == 0.0


def test_grayscale_input_is_supported():
    detector = motion()
    detector.measure(np.zeros((240, 320), np.uint8))
    gray_person = np.zeros((240, 320), np.uint8)
    gray_person[60:200, 100:160] = 220
    assert ratio(detector, gray_person) > 0.05


def test_aspect_ratio_change_restarts_background():
    detector = motion()
    detector.measure(scene())  # 4:3
    assert ratio(detector, np.full((320, 320, 3), 200, np.uint8)) == 0.0  # 1:1, new background


def test_same_aspect_ratio_at_other_resolution_is_compared():
    detector = motion()
    detector.measure(scene(30))  # 320x240
    double = np.full((480, 640, 3), 30, np.uint8)  # same 4:3 scene at twice the size
    assert ratio(detector, double) == 0.0
    double[120:400, 200:320] = 220
    assert ratio(detector, double) > 0.05


def test_reset_forgets_background():
    detector = motion()
    detector.measure(scene(30))
    detector.reset()
    assert ratio(detector, scene(200)) == 0.0


@pytest.mark.parametrize("blur", [0, 1])
def test_blur_can_be_disabled(blur):
    detector = motion(blur=blur)
    detector.measure(scene())
    assert ratio(detector, with_person(scene())) > 0.05


def test_even_blur_is_rounded_up_to_odd():
    assert motion(blur=4).blur == 5


def test_moving_uses_min_area():
    small = motion(min_area=0.1)
    small.measure(scene())
    assert small.measure(with_person(scene())).moving  # ~11 % of the image changed
    large = motion(min_area=0.2)
    large.measure(scene())
    assert not large.measure(with_person(scene())).moving


@pytest.mark.parametrize("width", [320, 160])
def test_bbox_is_in_frame_pixels(width):
    detector = motion(blur=0, width=width)
    detector.measure(scene())
    assert detector.measure(with_person(scene(), x=100)).mask_bbox == (100, 60, 160, 200)


def test_detect_provides_the_motion_annotation():
    values = motion().detect(make_frame(moving=None, image=scene()))
    assert set(values) == {MOTION}
    assert values[MOTION].ratio == 0.0


def test_registered_as_motion():
    assert detectors.get("motion") is MotionDetector
    assert MotionDetector.provides == (MOTION,)
    assert MotionDetector.requires == ()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"threshold": 0}, "threshold"),
        ({"threshold": GREY_LEVELS}, "threshold"),
        ({"min_area": 0}, "min_area"),
        ({"min_area": 1.5}, "min_area"),
        ({"width": MIN_WIDTH - 1}, "width"),
        ({"blur": -1}, "blur"),
        ({"learning_rate": 0}, "learning_rate"),
        ({"learning_rate": 2}, "learning_rate"),
    ],
)
def test_rejects_invalid_settings(kwargs, message):
    with pytest.raises(ValueError, match=message):
        motion(**kwargs)


class TestMotionContract(testing.DetectorContract):
    component = MotionDetector
    name = "motion"
    invalid_options = ({"threshold": 0}, {"min_area": 2}, {"width": 1}, {"blur": -1})

    def test_the_contract_frames_show_motion(self):
        outputs = self._outputs(self.create())
        assert any(values[MOTION].moving for values in outputs)
