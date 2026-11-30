"""``yolo_pose`` and ``yolo_pose_ultralytics``: people and keypoints from YOLO-pose.

Both run the same model family and share one decoder; they differ only in
the runtime. Weights are never shipped: the model path comes from config.
"""

from collections.abc import Sequence

import numpy as np

from ipcam.detectors._pose import Letterbox, PoseDetector, decode_yolo_pose, yolo_input
from ipcam.detectors._runtimes import Engine, openvino_engine, ultralytics_engine
from ipcam.sdk import DetectorContext, detectors
from ipcam.sdk.annotations import Person


class _YoloPose(PoseDetector):
    def _prepare(self, image: np.ndarray) -> tuple[np.ndarray, Letterbox]:
        return yolo_input(image, self.input_size)

    def _decode(self, outputs: Sequence[np.ndarray], geometry: Letterbox) -> tuple[Person, ...]:
        return decode_yolo_pose(outputs[0], geometry, min_score=self.min_score, iou=self.iou)


@detectors.register("yolo_pose")
class YoloPoseDetector(_YoloPose):
    """YOLO-pose exported to OpenVINO IR (or ONNX), on an Intel CPU / iGPU. Provides ``PEOPLE``."""

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: DetectorContext,
        *,
        model: str,
        device: str = "AUTO",
        min_score: float = 0.5,
        iou: float = 0.45,
        input_size: int = 640,
        engine: Engine | None = None,
    ) -> None:
        """Load *model*: an IR folder (``.xml`` + ``.bin``) or file, or an ONNX file.

        Args:
            context: Camera and instance names.
            model: Path to the exported model (never shipped with ipcam).
            device: OpenVINO device: ``CPU``, ``GPU`` (iGPU) or ``AUTO``.
            min_score: Person confidence to keep a detection.
            iou: Overlap above which duplicate detections are merged (NMS).
            input_size: Square model input side, as exported.
            engine: Pre-built inference function (tests); skips loading *model*.
        """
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
        return openvino_engine(model, self.device)


@detectors.register("yolo_pose_ultralytics")
class YoloPoseUltralyticsDetector(_YoloPose):
    """YOLO-pose ``.pt`` run by Ultralytics + PyTorch (CPU or CUDA). Provides ``PEOPLE``.

    For development, export and NVIDIA hosts; production uses ``yolo_pose``.
    """

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: DetectorContext,
        *,
        model: str,
        device: str = "cpu",
        min_score: float = 0.5,
        iou: float = 0.45,
        input_size: int = 640,
        engine: Engine | None = None,
    ) -> None:
        """Load *model* (a ``.pt`` file or a folder holding one).

        Args:
            context: Camera and instance names.
            model: Path to the weights (never shipped with ipcam).
            device: PyTorch device, e.g. ``cpu`` or ``cuda:0``.
            min_score: Person confidence to keep a detection.
            iou: Overlap above which duplicate detections are merged (NMS).
            input_size: Square model input side.
            engine: Pre-built inference function (tests); skips loading *model*.
        """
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
        return ultralytics_engine(model, self.device)
