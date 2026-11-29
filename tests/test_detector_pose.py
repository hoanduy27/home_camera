"""Pose detectors: decoders on synthetic tensors, runtimes with fake modules, contracts."""

import sys
import types

import numpy as np
import pytest

import ipcam.detectors.rtmo_pose as rtmo
import ipcam.detectors.yolo_pose as yolo
from ipcam import testing
from ipcam.detectors import DetectorContext, detectors
from ipcam.detectors._pose import (
    PAD_GREY,
    Letterbox,
    PoseDetector,
    box_iou,
    decode_rtmo,
    decode_yolo_pose,
    letterbox,
    nms,
    rtmo_input,
    yolo_input,
)
from ipcam.detectors._runtimes import (
    RuntimeMissingError,
    model_file,
    onnxruntime_engine,
    openvino_engine,
    ultralytics_engine,
)
from ipcam.detectors.rtmo_pose import RtmoPoseDetector
from ipcam.detectors.yolo_pose import YoloPoseDetector, YoloPoseUltralyticsDetector
from ipcam.sdk.annotations import PEOPLE, Keypoint, Person

FRAME_H, FRAME_W = 480, 640
SIZE = 640
CONTEXT = DetectorContext("cam", "Cam", "people")


def keypoints_in(box) -> np.ndarray:
    """17 keypoints spread down the middle of *box* (x1, y1, x2, y2)."""
    x1, y1, x2, y2 = box
    ys = np.linspace(y1 + 5, y2 - 5, 17)
    return np.stack([np.full(17, (x1 + x2) / 2), ys], axis=1)


# ---------------------------------------------------------------- geometry


def test_letterbox_centred_and_top_left():
    image = np.full((FRAME_H, FRAME_W, 3), 200, np.uint8)
    canvas, box = letterbox(image, SIZE, centre=True)
    assert canvas.shape == (SIZE, SIZE, 3)
    assert (box.scale, box.pad_x, box.pad_y) == (1.0, 0, 80)
    assert canvas[0, 0, 0] == PAD_GREY
    assert canvas[80, 0, 0] == 200
    canvas, box = letterbox(image, SIZE, centre=False)
    assert (box.pad_x, box.pad_y) == (0, 0)
    assert canvas[SIZE - 1, 0, 0] == PAD_GREY  # padding at the bottom


def test_letterbox_maps_back_and_clips():
    box = Letterbox(scale=0.5, pad_x=10, pad_y=20, width=100, height=50)
    points = np.array([[10.0, 20.0], [60.0, 45.0], [500.0, -5.0]])
    assert box.to_frame(points).tolist() == [[0.0, 0.0], [100.0, 50.0], [100.0, 0.0]]


def test_model_inputs():
    image = np.zeros((FRAME_H, FRAME_W, 3), np.uint8)
    image[..., 2] = 255  # red in BGR
    yolo, _ = yolo_input(image, SIZE)
    assert yolo.shape == (1, 3, SIZE, SIZE)
    assert yolo.dtype == np.float32
    assert yolo[0, 0, SIZE // 2, 0] == 1.0  # RGB, scaled to 0..1: red is channel 0
    rtmo, _ = rtmo_input(image, SIZE)
    assert rtmo[0, 2, 0, 0] == 255.0  # BGR, raw pixels: red is channel 2


def test_nms_and_iou():
    boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [20, 20, 30, 30]], np.float32)
    scores = np.array([0.8, 0.9, 0.7])
    assert nms(boxes, scores, 0.5) == [1, 2]
    assert nms(boxes, scores, 0.9) == [1, 0, 2]
    assert nms(boxes[:0], scores[:0], 0.5) == []
    assert box_iou(boxes[0], np.array([[0, 0, 0, 0]], np.float32)).tolist() == [0.0]


# ---------------------------------------------------------------- YOLO-pose


def yolo_candidate(box, score, *, pad_y=80) -> np.ndarray:
    """One YOLO-pose row (56 values) in input pixels for a frame-pixel *box*."""
    x1, y1, x2, y2 = box
    kps = keypoints_in(box) + np.array([0.0, pad_y])
    triplets = np.concatenate([kps, np.full((17, 1), 0.9)], axis=1).ravel()
    head = [(x1 + x2) / 2, (y1 + y2) / 2 + pad_y, x2 - x1, y2 - y1, score]
    return np.concatenate([head, triplets]).astype(np.float32)


def yolo_output(*rows) -> np.ndarray:
    return np.stack(rows, axis=1)[None]  # (1, 56, N), as exported


GEOMETRY = Letterbox(scale=1.0, pad_x=0, pad_y=80, width=FRAME_W, height=FRAME_H)
PERSON_BOX = (100.0, 50.0, 200.0, 350.0)


def test_decode_yolo_pose_filters_suppresses_and_maps_back():
    output = yolo_output(
        yolo_candidate(PERSON_BOX, 0.9),
        yolo_candidate((102.0, 52.0, 202.0, 352.0), 0.8),  # duplicate: suppressed
        yolo_candidate((400.0, 100.0, 450.0, 200.0), 0.3),  # below min_score
        yolo_candidate((400.0, 100.0, 500.0, 300.0), 0.6),
    )
    people = decode_yolo_pose(output, GEOMETRY, min_score=0.5, iou=0.45)
    assert [round(p.score, 2) for p in people] == [0.9, 0.6]
    first = people[0]
    assert first.box == pytest.approx(PERSON_BOX)
    np.testing.assert_allclose(first.keypoints, keypoints_in(PERSON_BOX), atol=1e-4)
    np.testing.assert_allclose(first.keypoint_scores, 0.9, atol=1e-6)
    assert first.keypoints[Keypoint.LEFT_HIP].shape == (2,)


def test_decode_yolo_pose_accepts_transposed_output():
    output = yolo_output(yolo_candidate(PERSON_BOX, 0.9)).transpose(0, 2, 1)  # (1, N, 56)
    (person,) = decode_yolo_pose(output, GEOMETRY, min_score=0.5, iou=0.45)
    assert person.box == pytest.approx(PERSON_BOX)


def test_decode_yolo_pose_rejects_other_shapes():
    with pytest.raises(ValueError, match="56 values per candidate"):
        decode_yolo_pose(np.zeros((1, 10, 20), np.float32), GEOMETRY, min_score=0.5, iou=0.5)


def test_decode_yolo_pose_with_nobody():
    assert decode_yolo_pose(yolo_output(yolo_candidate(PERSON_BOX, 0.1)), GEOMETRY,
                            min_score=0.5, iou=0.5) == ()  # fmt: skip


# ---------------------------------------------------------------- RTMO


def rtmo_outputs(*people) -> list[np.ndarray]:
    dets = np.array([[*box, score] for box, score in people], np.float32)
    kps = np.array(
        [np.concatenate([keypoints_in(box), np.full((17, 1), 0.8)], axis=1) for box, _ in people],
        np.float32,
    )
    return [dets[None], kps[None]]


TOP_LEFT = Letterbox(scale=0.5, pad_x=0, pad_y=0, width=FRAME_W * 2, height=FRAME_H * 2)


def test_decode_rtmo_scales_back_and_filters():
    outputs = rtmo_outputs((PERSON_BOX, 0.9), ((300.0, 10.0, 350.0, 90.0), 0.2))
    (person,) = decode_rtmo(outputs, TOP_LEFT, min_score=0.5, iou=0.45)
    assert person.box == pytest.approx(tuple(v * 2 for v in PERSON_BOX))
    np.testing.assert_allclose(person.keypoints, keypoints_in(PERSON_BOX) * 2, atol=1e-3)
    np.testing.assert_allclose(person.keypoint_scores, 0.8, atol=1e-6)


@pytest.mark.parametrize(
    ("outputs", "message"),
    [
        ([np.zeros((1, 1, 5), np.float32)], "2 outputs"),
        ([np.zeros((1, 2, 5), np.float32), np.zeros((1, 1, 17, 3), np.float32)], "disagree"),
    ],
)
def test_decode_rtmo_rejects_bad_outputs(outputs, message):
    with pytest.raises(ValueError, match=message):
        decode_rtmo(outputs, TOP_LEFT, min_score=0.5, iou=0.5)


def test_person_validates_shapes_and_is_read_only():
    good = Person(box=(0, 0, 1, 2), score=1.0, keypoints=np.zeros((17, 2), np.float32),
                  keypoint_scores=np.zeros(17, np.float32))  # fmt: skip
    assert (good.width, good.height) == (1, 2)
    with pytest.raises(ValueError, match="read-only"):
        good.keypoints[0, 0] = 1
    with pytest.raises(ValueError, match="keypoints must have shape"):
        Person(box=(0, 0, 1, 1), score=1.0, keypoints=np.zeros((5, 2)),
               keypoint_scores=np.zeros(17))  # fmt: skip
    with pytest.raises(ValueError, match="keypoint_scores must have shape"):
        Person(box=(0, 0, 1, 1), score=1.0, keypoints=np.zeros((17, 2)),
               keypoint_scores=np.zeros(5))  # fmt: skip


# ---------------------------------------------------------------- detectors


class FakeEngine:
    """Returns fixed outputs and records the input it was given."""

    def __init__(self, outputs) -> None:
        self.outputs = outputs
        self.inputs: list[np.ndarray] = []

    def __call__(self, tensor):
        self.inputs.append(tensor)
        return self.outputs


def frame(height=FRAME_H, width=FRAME_W):
    return testing.make_frame(image=np.zeros((height, width, 3), np.uint8))


def test_yolo_pose_detects_people_in_frame_pixels():
    engine = FakeEngine([yolo_output(yolo_candidate(PERSON_BOX, 0.9))])
    detector = YoloPoseDetector(CONTEXT, model="unused", engine=engine)
    assert detector.status() == {"people": None}
    values = detector.detect(frame())
    (person,) = values[PEOPLE]
    assert person.box == pytest.approx(PERSON_BOX)
    assert engine.inputs[0].shape == (1, 3, 640, 640)
    assert detector.status() == {"people": 1}


def test_ultralytics_detector_shares_the_decoder():
    engine = FakeEngine([yolo_output(yolo_candidate(PERSON_BOX, 0.9))])
    detector = YoloPoseUltralyticsDetector(CONTEXT, model="unused", engine=engine)
    (person,) = detector.detect(frame())[PEOPLE]
    assert person.box == pytest.approx(PERSON_BOX)
    assert detector.device == "cpu"


def test_rtmo_detector():
    engine = FakeEngine(rtmo_outputs((PERSON_BOX, 0.9)))
    detector = RtmoPoseDetector(CONTEXT, model="unused", engine=engine, input_size=640)
    (person,) = detector.detect(frame())[PEOPLE]
    assert person.box == pytest.approx(PERSON_BOX)  # 640x480 fits 640 at scale 1, top-left


def test_detectors_load_their_runtime(monkeypatch):
    loaded = []

    def fake_loader(name):
        def load(model, *args):
            loaded.append((name, model, *args))
            return FakeEngine([])

        return load

    monkeypatch.setattr(yolo, "openvino_engine", fake_loader("ov"))
    monkeypatch.setattr(yolo, "ultralytics_engine", fake_loader("ul"))
    monkeypatch.setattr(rtmo, "openvino_engine", fake_loader("ov"))
    monkeypatch.setattr(rtmo, "onnxruntime_engine", fake_loader("ort"))
    YoloPoseDetector(CONTEXT, model="m.xml", device="GPU")
    YoloPoseUltralyticsDetector(CONTEXT, model="m.pt", device="cuda:0")
    RtmoPoseDetector(CONTEXT, model="r.onnx")
    RtmoPoseDetector(CONTEXT, model="r.onnx", runtime="onnxruntime")
    assert loaded == [
        ("ov", "m.xml", "GPU"),
        ("ul", "m.pt", "cuda:0"),
        ("ov", "r.onnx", "AUTO"),
        ("ort", "r.onnx"),
    ]


def test_all_pose_detectors_are_registered():
    assert {"yolo_pose", "yolo_pose_ultralytics", "rtmo_pose"} <= set(detectors.names())


def test_base_hooks_are_abstract():
    base = PoseDetector.__new__(PoseDetector)
    for call in (lambda: base._load("m"), lambda: base._prepare(None),
                 lambda: base._decode([], GEOMETRY)):  # fmt: skip
        with pytest.raises(NotImplementedError):
            call()


# ---------------------------------------------------------------- contracts


class _PoseContract(testing.DetectorContract):
    invalid_options = (
        {"min_score": 0},
        {"iou": 1.5},
        {"input_size": 100},
        {"engine": "not-callable"},
    )

    def engine(self):
        raise NotImplementedError

    def options(self):
        return {"model": "unused", "engine": self.engine()}


class TestYoloPoseContract(_PoseContract):
    component = YoloPoseDetector
    name = "yolo_pose"

    def engine(self):
        return FakeEngine([yolo_output(yolo_candidate((10.0, 10.0, 60.0, 110.0), 0.9, pad_y=80))])


class TestYoloPoseUltralyticsContract(TestYoloPoseContract):
    component = YoloPoseUltralyticsDetector
    name = "yolo_pose_ultralytics"


class TestRtmoPoseContract(_PoseContract):
    component = RtmoPoseDetector
    name = "rtmo_pose"
    invalid_options = (*_PoseContract.invalid_options, {"runtime": "tensorrt"})

    def engine(self):
        return FakeEngine(rtmo_outputs(((10.0, 10.0, 60.0, 110.0), 0.9)))


# ---------------------------------------------------------------- runtimes (fake modules)


def test_model_file(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"")
    (tmp_path / "a.xml").write_text("")
    assert model_file(str(tmp_path), (".xml", ".onnx")) == tmp_path / "a.xml"
    assert model_file(str(tmp_path / "a.xml"), (".xml",)) == tmp_path / "a.xml"
    with pytest.raises(ValueError, match=r"model: no \.onnx file at"):
        model_file(str(tmp_path), (".onnx",))
    with pytest.raises(ValueError, match="model: no"):
        model_file(str(tmp_path / "missing.xml"), (".xml",))


@pytest.fixture
def model(tmp_path):
    for name in ("m.xml", "m.onnx", "m.pt"):
        (tmp_path / name).write_text("")
    return tmp_path


def test_openvino_engine(model, monkeypatch):
    calls = {}

    class Compiled:
        outputs = ("out0", "out1")

        def __call__(self, tensor):
            return {"out0": tensor * 2, "out1": [1, 2]}

    class Core:
        def read_model(self, path):
            calls["read"] = path
            return "model"

        def compile_model(self, model, device):
            calls["compile"] = (model, device)
            return Compiled()

    monkeypatch.setitem(sys.modules, "openvino", types.SimpleNamespace(Core=Core))
    infer = openvino_engine(str(model), "GPU")
    out = infer(np.ones(2))
    assert calls == {"read": str(model / "m.xml"), "compile": ("model", "GPU")}
    assert [o.tolist() for o in out] == [[2.0, 2.0], [1, 2]]


def test_onnxruntime_engine(model, monkeypatch):
    class Session:
        def __init__(self, path, providers):
            self.path, self.providers = path, providers

        def get_inputs(self):
            return [types.SimpleNamespace(name="images")]

        def run(self, names, feeds):
            return [feeds["images"] + 1]

    monkeypatch.setitem(sys.modules, "onnxruntime", types.SimpleNamespace(InferenceSession=Session))
    (out,) = onnxruntime_engine(str(model))(np.zeros(3))
    assert out.tolist() == [1.0, 1.0, 1.0]


class FakeTorchTensor:
    def __init__(self, value):
        self.value = value

    def to(self, device):
        return self

    def float(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return np.asarray(self.value)


class FakeNetwork:
    def __init__(self, *, tuple_output: bool) -> None:
        self.tuple_output = tuple_output

    def to(self, device):
        self.device = device
        return self

    def eval(self):
        return self

    def __call__(self, tensor):
        out = FakeTorchTensor(tensor.value * 3)
        return (out, "raw head") if self.tuple_output else out


class NoGrad:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.mark.parametrize("tuple_output", [True, False])
def test_ultralytics_engine(model, monkeypatch, tuple_output):
    network = FakeNetwork(tuple_output=tuple_output)
    fake_torch = types.SimpleNamespace(no_grad=NoGrad, from_numpy=FakeTorchTensor)
    fake_ultralytics = types.SimpleNamespace(YOLO=lambda path: types.SimpleNamespace(model=network))
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultralytics)
    (out,) = ultralytics_engine(str(model), "cpu")(np.ones(2))
    assert out.tolist() == [3.0, 3.0]
    assert network.device == "cpu"


@pytest.mark.parametrize(
    ("module", "load", "extra"),
    [
        ("openvino", lambda m: openvino_engine(m, "CPU"), "openvino"),
        ("onnxruntime", onnxruntime_engine, "onnxruntime"),
        ("ultralytics", lambda m: ultralytics_engine(m, "cpu"), "ultralytics"),
    ],
)
def test_missing_runtime_names_the_extra(model, monkeypatch, module, load, extra):
    monkeypatch.setitem(sys.modules, module, None)  # import raises ImportError
    with pytest.raises(RuntimeMissingError, match=rf"install ipcam\[{extra}\]"):
        load(str(model))
