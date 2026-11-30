"""Pose-model pre- and post-processing shared by the pose detectors (pure NumPy).

Nothing here imports a model runtime, so it is tested with synthetic tensors.
Coordinates follow two conventions:

- **YOLO-pose** (Ultralytics export, v8 / 11): input letterboxed to a square,
  centred, padded with grey; output ``(1, 4 + 1 + 17 * 3, N)`` rows of
  ``cx, cy, w, h, score, (x, y, visibility) * 17`` in input pixels.
- **RTMO** (MMPose ONNX export, as run by rtmlib): input resized into the
  top-left corner of a grey square; outputs ``dets (1, N, 5)`` as
  ``x1, y1, x2, y2, score`` and ``keypoints (1, N, 17, 3)`` as ``x, y, score``,
  in input pixels.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from ipcam.detectors._runtimes import Engine
from ipcam.sdk import Annotations, Detector, DetectorContext, Frame
from ipcam.sdk.annotations import KEYPOINT_COUNT, PEOPLE, Person

PAD_GREY = 114
"""Letterbox padding value used by both model families' training pipelines."""
BOX_FIELDS = 4
"""``cx, cy, w, h`` or ``x1, y1, x2, y2``."""
KEYPOINT_FIELDS = 3
"""``x, y, score`` per keypoint."""
YOLO_ROW = BOX_FIELDS + 1 + KEYPOINT_COUNT * KEYPOINT_FIELDS
"""Values per candidate in a YOLO-pose output: 56."""
MAX_GREY = 255.0
"""8-bit pixel range, for scaling inputs to 0..1."""
HALF = 0.5
RTMO_OUTPUTS = 2
"""RTMO's ONNX export has two outputs: detections and keypoints."""


@dataclass(frozen=True, slots=True)
class Letterbox:
    """How a frame was fitted into the model input, to map coordinates back."""

    scale: float
    """Input pixels per frame pixel."""
    pad_x: float
    pad_y: float
    width: int
    """Frame width (for clipping)."""
    height: int

    def to_frame(self, xy: np.ndarray) -> np.ndarray:
        """Map ``(..., 2)`` input coordinates back to clipped frame pixels."""
        out = (xy - (self.pad_x, self.pad_y)) / self.scale
        out[..., 0] = out[..., 0].clip(0, self.width)
        out[..., 1] = out[..., 1].clip(0, self.height)
        return out


def letterbox(image: np.ndarray, size: int, *, centre: bool) -> tuple[np.ndarray, Letterbox]:
    """Resize *image* to fit a ``size`` square keeping its aspect, padded with grey.

    Args:
        image: BGR frame.
        size: Model input side in pixels.
        centre: Centre the image (YOLO) or put it in the top-left corner (RTMO).
    """
    height, width = image.shape[:2]
    scale = min(size / width, size / height)
    new_w, new_h = round(width * scale), round(height * scale)
    canvas = np.full((size, size, 3), PAD_GREY, np.uint8)
    pad_x = (size - new_w) * HALF if centre else 0.0
    pad_y = (size - new_h) * HALF if centre else 0.0
    left, top = round(pad_x), round(pad_y)
    canvas[top : top + new_h, left : left + new_w] = cv2.resize(
        image, (new_w, new_h), interpolation=cv2.INTER_LINEAR
    )
    return canvas, Letterbox(scale, left, top, width, height)


def yolo_input(image: np.ndarray, size: int) -> tuple[np.ndarray, Letterbox]:
    """YOLO-pose input: centred letterbox, RGB, 0..1, ``(1, 3, size, size)`` float32."""
    canvas, box = letterbox(image, size, centre=True)
    rgb = canvas[:, :, ::-1].astype(np.float32) / MAX_GREY
    return np.ascontiguousarray(rgb.transpose(2, 0, 1)[None]), box


def rtmo_input(image: np.ndarray, size: int) -> tuple[np.ndarray, Letterbox]:
    """RTMO input: top-left letterbox, BGR, 0..255, ``(1, 3, size, size)`` float32.

    The exported model normalises internally (rtmlib feeds raw pixels).
    """
    canvas, box = letterbox(image, size, centre=False)
    return np.ascontiguousarray(canvas.astype(np.float32).transpose(2, 0, 1)[None]), box


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float) -> list[int]:
    """Greedy non-maximum suppression; returns kept indices, best first.

    Args:
        boxes: ``(N, 4)`` as ``x1, y1, x2, y2``.
        scores: ``(N,)``.
        iou: Boxes overlapping a kept one by more than this are dropped.
    """
    order = list(np.argsort(-scores, kind="stable"))
    keep: list[int] = []
    while order:
        best = order.pop(0)
        keep.append(int(best))
        if not order:
            break
        rest = np.asarray(order)
        overlap = box_iou(boxes[best], boxes[rest])
        order = [int(i) for i in rest[overlap <= iou]]
    return keep


def box_iou(box: np.ndarray, others: np.ndarray) -> np.ndarray:
    """IoU of one ``x1, y1, x2, y2`` box with each row of *others*."""
    x1 = np.maximum(box[0], others[:, 0])
    y1 = np.maximum(box[1], others[:, 1])
    x2 = np.minimum(box[2], others[:, 2])
    y2 = np.minimum(box[3], others[:, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area = (box[2] - box[0]) * (box[3] - box[1])
    areas = (others[:, 2] - others[:, 0]) * (others[:, 3] - others[:, 1])
    union = area + areas - inter
    return np.divide(inter, union, out=np.zeros_like(inter, dtype=np.float64), where=union > 0)


def _persons(
    boxes: np.ndarray, scores: np.ndarray, keypoints: np.ndarray, geometry: Letterbox
) -> tuple[Person, ...]:
    """Map input-space detections back to frame pixels as :class:`Person` s."""
    corners = geometry.to_frame(boxes.reshape(-1, 2, 2).astype(np.float64)).reshape(-1, 4)
    points = geometry.to_frame(keypoints[:, :, :2].astype(np.float64))
    return tuple(
        Person(
            box=(float(c[0]), float(c[1]), float(c[2]), float(c[3])),
            score=float(score),
            keypoints=pts.astype(np.float32),
            keypoint_scores=kps[:, 2].astype(np.float32),
        )
        for c, score, pts, kps in zip(corners, scores, points, keypoints, strict=True)
    )


def _select(boxes: np.ndarray, scores: np.ndarray, *, min_score: float, iou: float) -> np.ndarray:
    candidates = np.flatnonzero(scores >= min_score)
    kept = nms(boxes[candidates], scores[candidates], iou)
    return candidates[kept]


def decode_yolo_pose(
    output: np.ndarray, geometry: Letterbox, *, min_score: float, iou: float
) -> tuple[Person, ...]:
    """Decode a YOLO-pose output (``(1, 56, N)`` or ``(1, N, 56)``) into people.

    Raises:
        ValueError: If the output doesn't have 56 values per candidate.
    """
    rows = np.asarray(output, dtype=np.float32).reshape(-1, *output.shape[-2:])[0]
    if rows.shape[0] == YOLO_ROW:
        rows = rows.T
    if rows.shape[1] != YOLO_ROW:
        msg = f"YOLO-pose output must have {YOLO_ROW} values per candidate, got {output.shape}"
        raise ValueError(msg)
    centre, size = rows[:, 0:2], rows[:, 2:4]
    boxes = np.concatenate([centre - size * HALF, centre + size * HALF], axis=1)
    scores = rows[:, BOX_FIELDS]
    keypoints = rows[:, BOX_FIELDS + 1 :].reshape(-1, KEYPOINT_COUNT, KEYPOINT_FIELDS)
    keep = _select(boxes, scores, min_score=min_score, iou=iou)
    return _persons(boxes[keep], scores[keep], keypoints[keep], geometry)


def decode_rtmo(
    outputs: Sequence[np.ndarray], geometry: Letterbox, *, min_score: float, iou: float
) -> tuple[Person, ...]:
    """Decode RTMO outputs ``(dets, keypoints)`` into people.

    Raises:
        ValueError: If the outputs don't have the RTMO shapes.
    """
    if len(outputs) < RTMO_OUTPUTS:
        msg = f"RTMO returns {RTMO_OUTPUTS} outputs (dets, keypoints), got {len(outputs)}"
        raise ValueError(msg)
    dets = np.asarray(outputs[0], dtype=np.float32).reshape(-1, BOX_FIELDS + 1)
    keypoints = np.asarray(outputs[1], dtype=np.float32).reshape(
        -1, KEYPOINT_COUNT, KEYPOINT_FIELDS
    )
    if len(dets) != len(keypoints):
        msg = f"RTMO dets and keypoints disagree: {len(dets)} vs {len(keypoints)} people"
        raise ValueError(msg)
    boxes, scores = dets[:, :BOX_FIELDS], dets[:, BOX_FIELDS]
    keep = _select(boxes, scores, min_score=min_score, iou=iou)
    return _persons(boxes[keep], scores[keep], keypoints[keep], geometry)


MIN_INPUT = 32
"""Pose models downsample by 32: inputs are multiples of it."""


class PoseDetector(Detector):
    """Base for pose detectors: preprocess, run the engine, decode to ``PEOPLE``.

    Subclasses set ``_prepare`` (frame to input tensor) and ``_decode``
    (outputs to people) and load their runtime in ``_load``.
    """

    provides = (PEOPLE,)

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: DetectorContext,
        *,
        model: str,
        min_score: float,
        iou: float,
        input_size: int,
        engine: Engine | None,
    ) -> None:
        """Validate the shared options; load the runtime unless *engine* is given (tests).

        Raises:
            ValueError: For an invalid option (named in the message), a missing
                model file or a runtime that isn't installed.
        """
        super().__init__(context)
        if not 0 < min_score <= 1:
            msg = "min_score must be within (0, 1]"
            raise ValueError(msg)
        if not 0 < iou <= 1:
            msg = "iou must be within (0, 1]"
            raise ValueError(msg)
        if input_size < MIN_INPUT or input_size % MIN_INPUT:
            msg = f"input_size must be a positive multiple of {MIN_INPUT}"
            raise ValueError(msg)
        if engine is not None and not callable(engine):
            msg = "engine must be callable"
            raise ValueError(msg)
        self.min_score = min_score
        self.iou = iou
        self.input_size = input_size
        self._engine = engine if engine is not None else self._load(model)
        self._last_count: int | None = None

    def _load(self, model: str) -> Engine:
        raise NotImplementedError

    def _prepare(self, image: np.ndarray) -> tuple[np.ndarray, Letterbox]:
        raise NotImplementedError

    def _decode(self, outputs: Sequence[np.ndarray], geometry: Letterbox) -> tuple[Person, ...]:
        raise NotImplementedError

    def detect(self, frame: Frame) -> Annotations:
        """See :meth:`ipcam.sdk.Detector.detect`."""
        tensor, geometry = self._prepare(frame.image)
        people = self._decode(self._engine(tensor), geometry)
        self._last_count = len(people)
        return {PEOPLE: people}

    def status(self) -> Mapping[str, object]:
        """People in the latest frame, for ``/cameras`` (the stage adds timings)."""
        return {"people": self._last_count}
