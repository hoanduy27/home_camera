"""Fakes and contract tests for ipcam components (needs the ``ipcam[testing]`` extra).

See :mod:`ipcam.testing.contracts` for how to run a contract against your
component.
"""

from ipcam.testing.contracts import (
    CAMERA,
    OTHER_CAMERA,
    DetectorContract,
    GatewayContract,
    NotifierContract,
    PluginContract,
    SourceContract,
    same,
)
from ipcam.testing.fakes import (
    FRAME_SHAPE,
    SAMPLES,
    T0,
    FakeClock,
    RecordingNotifier,
    ScriptedSource,
    make_frame,
    make_person,
    registered,
    sample_annotations,
)

__all__ = [
    "CAMERA",
    "FRAME_SHAPE",
    "OTHER_CAMERA",
    "SAMPLES",
    "T0",
    "DetectorContract",
    "FakeClock",
    "GatewayContract",
    "NotifierContract",
    "PluginContract",
    "RecordingNotifier",
    "ScriptedSource",
    "SourceContract",
    "make_frame",
    "make_person",
    "registered",
    "same",
    "sample_annotations",
]
