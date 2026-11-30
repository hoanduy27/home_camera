"""``rtmo_pose``: people and keypoints from RTMO (MMPose, Apache-2.0).

RTMO is a one-stage multi-person pose model with COCO-17 keypoints, like
YOLO-pose, under a licence compatible with this repository. Weights are never
shipped: the model path comes from config.
"""

from collections.abc import Sequence
from typing import Literal

import numpy as np

from ipcam.detectors._pose import Letterbox, PoseDetector, decode_rtmo, rtmo_input
from ipcam.detectors._runtimes import Engine, onnxruntime_engine, openvino_engine
from ipcam.sdk import DetectorContext, detectors
from ipcam.sdk.annotations import Person

RUNTIMES = ("openvino", "onnxruntime")
"""Runtimes that can run RTMO's ONNX export."""


@detectors.register("rtmo_pose")
class RtmoPoseDetector(PoseDetector):
    """RTMO exported to ONNX, run with OpenVINO or ONNX Runtime. Provides ``PEOPLE``."""

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: DetectorContext,
        *,
        model: str,
        runtime: Literal["openvino", "onnxruntime"] = "openvino",
        device: str = "AUTO",
        min_score: float = 0.5,
        iou: float = 0.45,
        input_size: int = 640,
        engine: Engine | None = None,
    ) -> None:
        """Load *model*: an ONNX file (or a folder holding one).

        Args:
            context: Camera and instance names.
            model: Path to the RTMO ONNX export (never shipped with ipcam).
            runtime: ``openvino`` (Intel CPU / iGPU) or ``onnxruntime`` (CPU).
            device: OpenVINO device (``CPU``, ``GPU``, ``AUTO``); ignored by ONNX Runtime.
            min_score: Person confidence to keep a detection.
            iou: Overlap above which duplicate detections are merged (NMS).
            input_size: Square model input side, as exported.
            engine: Pre-built inference function (tests); skips loading *model*.
        """
        if runtime not in RUNTIMES:
            msg = f"runtime must be one of {', '.join(RUNTIMES)}"
            raise ValueError(msg)
        self.runtime = runtime
        self.device = device
        super().__init__(
            context,
            model=model,
            min_score=min_score,
            iou=iou,
            input_size=input_size,
            engine=engine,
        )

    def _load(self, model: str) -> Engine:
        if self.runtime == RUNTIMES[0]:
            return openvino_engine(model, self.device)
        return onnxruntime_engine(model)

    def _prepare(self, image: np.ndarray) -> tuple[np.ndarray, Letterbox]:
        return rtmo_input(image, self.input_size)

    def _decode(self, outputs: Sequence[np.ndarray], geometry: Letterbox) -> tuple[Person, ...]:
        return decode_rtmo(outputs, geometry, min_score=self.min_score, iou=self.iou)
