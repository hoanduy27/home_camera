"""Model runtimes for pose detectors, imported only when a detector is configured.

Each loader returns an :data:`Engine`: a function from an input tensor to the
model's output tensors. Runtimes are optional extras, never core
dependencies (D-001): ``ipcam[openvino]``, ``ipcam[onnxruntime]``,
``ipcam[ultralytics]``.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

type Engine = Callable[[np.ndarray], Sequence[np.ndarray]]
"""Runs the model: ``(1, 3, H, W)`` float32 input to its output tensors."""

OPENVINO_SUFFIXES = (".xml", ".onnx")
"""OpenVINO reads its IR (``.xml`` + ``.bin``) and ONNX directly."""
ONNX_SUFFIXES = (".onnx",)
TORCH_SUFFIXES = (".pt",)


def model_file(model: str, suffixes: Sequence[str]) -> Path:
    """Resolve *model* (a file, or a folder holding one) to a model file.

    Raises:
        ValueError: If no file with one of *suffixes* is found.
    """
    path = Path(model)
    if path.is_file() and path.suffix in suffixes:
        return path
    if path.is_dir():
        for suffix in suffixes:
            found = sorted(path.glob(f"*{suffix}"))
            if found:
                return found[0]
    wanted = " or ".join(suffixes)
    msg = f"model: no {wanted} file at {model!r}"
    raise ValueError(msg)


class RuntimeMissingError(ValueError):
    """A configured detector's runtime (an optional extra) isn't installed."""

    def __init__(self, runtime: str, extra: str) -> None:
        """Name the runtime and the extra that installs it."""
        super().__init__(f"the {runtime} runtime is not installed (install ipcam[{extra}])")


OPENVINO = ("OpenVINO", "openvino")
ONNXRUNTIME = ("ONNX Runtime", "onnxruntime")
ULTRALYTICS = ("Ultralytics", "ultralytics")
"""``(runtime name, extra)`` pairs for :class:`RuntimeMissingError`."""


def openvino_engine(model: str, device: str) -> Engine:
    """Compile *model* (IR or ONNX) with OpenVINO on *device* (``CPU``, ``GPU``, ``AUTO``).

    Raises:
        ValueError: If OpenVINO isn't installed or the model isn't found.
    """
    path = model_file(model, OPENVINO_SUFFIXES)
    try:
        import openvino  # noqa: PLC0415 - optional extra, imported only when configured
    except ImportError:
        raise RuntimeMissingError(*OPENVINO) from None
    core = openvino.Core()
    compiled = core.compile_model(core.read_model(str(path)), device)
    outputs = list(compiled.outputs)

    def infer(tensor: np.ndarray) -> list[np.ndarray]:
        result = compiled(tensor)
        return [np.asarray(result[output]) for output in outputs]

    return infer


def onnxruntime_engine(model: str) -> Engine:
    """Load *model* (ONNX) with ONNX Runtime on the CPU.

    Raises:
        ValueError: If ONNX Runtime isn't installed or the model isn't found.
    """
    path = model_file(model, ONNX_SUFFIXES)
    try:
        import onnxruntime  # noqa: PLC0415 - optional extra, imported only when configured
    except ImportError:
        raise RuntimeMissingError(*ONNXRUNTIME) from None
    session = onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name

    def infer(tensor: np.ndarray) -> list[np.ndarray]:
        return [np.asarray(out) for out in session.run(None, {name: tensor})]

    return infer


def ultralytics_engine(model: str, device: str) -> Engine:
    """Load a YOLO-pose ``.pt`` with Ultralytics and run its raw network on *device*.

    The raw output goes through ipcam's own decoder, so both YOLO-pose
    detectors decode identically.

    Raises:
        ValueError: If Ultralytics isn't installed or the model isn't found.
    """
    path = model_file(model, TORCH_SUFFIXES)
    try:
        import torch  # noqa: PLC0415 - optional extra, imported only when configured
        from ultralytics import YOLO  # noqa: PLC0415 - same
    except ImportError:
        raise RuntimeMissingError(*ULTRALYTICS) from None
    network = YOLO(str(path)).model.to(device).eval()

    def infer(tensor: np.ndarray) -> list[np.ndarray]:
        with torch.no_grad():
            out = network(torch.from_numpy(tensor).to(device))
        if isinstance(out, (list, tuple)):
            out = out[0]  # (predictions, raw head outputs)
        return [out.float().cpu().numpy()]

    return infer
