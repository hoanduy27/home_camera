"""``ipcam replay``: run a camera's pipeline on recorded clips and score the events.

Each clip runs through a fresh pipeline built from the camera's config
(detectors and plugins), with media-time timestamps, so a replay is
deterministic. Events are delivered only with ``notify``.

Labels (``--expect``) say which events each clip should produce::

    version: 1
    tolerance_s: 5               # default hit window: label time +- 5 s
    types: [fall.confirmed]      # scored event types (default: all labelled types)
    clips:
      fall-01.mp4:
        - {type: fall.confirmed, at: 14.0}
        - {type: fall.confirmed, at: 61.5, tolerance_s: 8}
      sofa-01.mp4: []            # normal activity: every scored event is a false alarm

A label is **hit** by the first unmatched event of its type within its
window (the **delay** is event time minus label time); unmatched labels are
**misses**; unmatched scored events are **false alarms**.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, NonNegativeFloat, PositiveFloat, ValidationError

from ipcam.app import build_dispatcher
from ipcam.config import Config, ConfigError, HeartbeatConfig, SourceConfig
from ipcam.dispatcher import Dispatcher, DispatchResult
from ipcam.events import Event
from ipcam.runtime import Runtime
from ipcam.sources import SourceError, sources

REPLAY_SOURCE = "opencv"
"""Clips are read with the OpenCV source in file mode (media time, every frame)."""
READ_TIMEOUT_S = 0.0
"""File sources never wait."""
DEFAULT_TOLERANCE_S = 5.0
DELAY_DECIMALS = 2
OFFSET_DECIMALS = 2


# --------------------------------------------------------------------------- labels
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Label(_Strict):
    """One expected event."""

    type: Annotated[str, Field(min_length=1)]
    at: NonNegativeFloat
    """Seconds from the start of the clip."""
    tolerance_s: PositiveFloat | None = None
    """Overrides the file's ``tolerance_s`` for this label."""


class Labels(_Strict):
    """The ``--expect`` file (schema version 1)."""

    version: Literal[1]
    tolerance_s: PositiveFloat = DEFAULT_TOLERANCE_S
    types: list[str] | None = None
    clips: dict[str, list[Label]]

    @property
    def scored_types(self) -> frozenset[str]:
        """Event types that count: ``types``, or every labelled type."""
        if self.types is not None:
            return frozenset(self.types)
        return frozenset(label.type for labels in self.clips.values() for label in labels)

    def for_clip(self, clip: Path) -> list[Label]:
        """Labels of *clip* (by file name).

        Raises:
            ConfigError: If the labels don't mention the clip.
        """
        try:
            return self.clips[clip.name]
        except KeyError:
            msg = f"labels have no entry for clip {clip.name!r} (use [] for 'no events')"
            raise ConfigError(msg) from None


def load_labels(path: Path) -> Labels:
    """Read and validate a labels file.

    Raises:
        ConfigError: If it can't be read or doesn't match the schema.
    """
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        labels = Labels.model_validate(data)
    except OSError as exc:
        msg = f"cannot read labels {path}: {exc.strerror}"
        raise ConfigError(msg) from None
    except (yaml.YAMLError, ValidationError) as exc:
        msg = f"invalid labels {path}: {exc}"
        raise ConfigError(msg) from None
    if labels.types is None and not labels.scored_types:
        msg = f"invalid labels {path}: no labelled events; list the scored `types`"
        raise ConfigError(msg)
    return labels


# --------------------------------------------------------------------------- running
@dataclass(frozen=True, slots=True)
class ReplayedEvent:
    """An event and where in the clip it happened."""

    event: Event
    offset_s: float

    def to_dict(self) -> dict[str, Any]:
        """``ipcam.event/v1`` fields plus ``offset_s``."""
        return {**self.event.to_dict(), "offset_s": round(self.offset_s, OFFSET_DECIMALS)}


@dataclass(slots=True)
class ClipRun:
    """What one clip produced."""

    clip: Path
    frames: int = 0
    events: list[ReplayedEvent] = field(default_factory=list)
    timings: dict[str, dict[str, float | None]] = field(default_factory=dict)
    """Per detector: ``ms_mean`` / ``ms_p95`` over the whole clip."""


def replay_clip(config: Config, camera: str, clip: Path, *, notify: bool = False) -> ClipRun:
    """Run *camera*'s detectors and plugins over every analysed frame of *clip*.

    Raises:
        ConfigError: For an unknown camera or a component that fails to build.
        SourceError: If the clip can't be opened.
    """
    if camera not in config.cameras:
        known = ", ".join(config.cameras) or "none"
        msg = f"unknown camera {camera!r} (configured: {known})"
        raise ConfigError(msg)
    cam = config.cameras[camera].model_copy(
        update={"enabled": True, "source": SourceConfig(type=REPLAY_SOURCE, url=str(clip))}
    )
    replay_config = config.model_copy(
        update={"cameras": {camera: cam}, "gateway": None, "heartbeat": HeartbeatConfig()}
    )
    run = ClipRun(clip)
    starts: list[float] = []  # media time 0 in wall-clock seconds

    def collect(event: Event, _result: DispatchResult) -> None:
        run.events.append(ReplayedEvent(event, event.time.timestamp() - starts[0]))

    dispatcher = build_dispatcher(config) if notify else Dispatcher([])
    runtime = Runtime(replay_config, dispatcher=dispatcher, on_event=collect, timing_window=None)
    worker = runtime.workers[camera]
    source = sources.create(REPLAY_SOURCE, camera=camera, url=str(clip), live=False)
    try:
        while True:
            try:
                frame = source.read(READ_TIMEOUT_S)
            except SourceError:
                break  # end of the clip
            if frame is None:  # pragma: no cover - file sources always return a frame
                continue
            if not starts:
                starts.append(frame.time.timestamp() - frame.monotonic)
            if worker.analyze(frame):
                run.frames += 1
    finally:
        source.close()
        runtime.stop()
    run.timings = {
        name: {k: v for k, v in status.items() if k in {"ms_mean", "ms_p95"}}
        for name, status in worker.status.detectors.items()
    }
    return run


# --------------------------------------------------------------------------- scoring
@dataclass(slots=True)
class Score:
    """Hits, misses and false alarms of one clip (or a total)."""

    hits: int = 0
    misses: int = 0
    false_alarms: int = 0
    delays: list[float] = field(default_factory=list)

    @property
    def mean_delay_s(self) -> float | None:
        """Mean detection delay of the hits, or ``None`` without hits."""
        return round(sum(self.delays) / len(self.delays), DELAY_DECIMALS) if self.delays else None

    def add(self, other: "Score") -> None:
        """Accumulate *other* into this score."""
        self.hits += other.hits
        self.misses += other.misses
        self.false_alarms += other.false_alarms
        self.delays += other.delays

    def to_dict(self) -> dict[str, Any]:
        """JSON form."""
        return {
            "hits": self.hits,
            "misses": self.misses,
            "false_alarms": self.false_alarms,
            "mean_delay_s": self.mean_delay_s,
            "delays_s": [round(d, DELAY_DECIMALS) for d in self.delays],
        }


def score(events: Sequence[ReplayedEvent], labels: Sequence[Label], labels_file: Labels) -> Score:
    """Match *events* against *labels* (see the module docstring)."""
    scored = labels_file.scored_types
    candidates = sorted((e for e in events if e.event.type in scored), key=lambda e: e.offset_s)
    used: set[int] = set()
    result = Score()
    for label in sorted(labels, key=lambda lb: lb.at):
        window = label.tolerance_s or labels_file.tolerance_s
        match = next(
            (
                i
                for i, e in enumerate(candidates)
                if i not in used
                and e.event.type == label.type
                and abs(e.offset_s - label.at) <= window
            ),
            None,
        )
        if match is None:
            result.misses += 1
        else:
            used.add(match)
            result.hits += 1
            result.delays.append(candidates[match].offset_s - label.at)
    result.false_alarms = len(candidates) - len(used)
    return result


def score_runs(runs: Sequence[ClipRun], labels: Labels) -> tuple[dict[str, Score], Score]:
    """Score every run against its labels; return per-clip scores and the total."""
    scores = {run.clip.name: score(run.events, labels.for_clip(run.clip), labels) for run in runs}
    total = Score()
    for clip_score in scores.values():
        total.add(clip_score)
    return scores, total


# --------------------------------------------------------------------------- output
def _table(rows: Sequence[Sequence[object]]) -> str:
    text = [[("-" if cell is None else str(cell)) for cell in row] for row in rows]
    widths = [max(len(row[i]) for row in text) for i in range(len(text[0]))]
    return "\n".join(
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
        for row in text
    )


def score_table(scores: Mapping[str, Score], total: Score) -> str:
    """Per-clip and total score as a text table."""
    header = ("clip", "hits", "misses", "false alarms", "mean delay s")
    rows = [(name, s.hits, s.misses, s.false_alarms, s.mean_delay_s) for name, s in scores.items()]
    rows.append(("TOTAL", total.hits, total.misses, total.false_alarms, total.mean_delay_s))
    return _table([header, *rows])


def timing_table(runs: Sequence[ClipRun]) -> str:
    """Per-clip detector cost as a text table."""
    rows = [
        (run.clip.name, name, t.get("ms_mean"), t.get("ms_p95"))
        for run in runs
        for name, t in run.timings.items()
    ]
    return _table([("clip", "detector", "ms mean", "ms p95"), *rows])


def report_json(
    runs: Sequence[ClipRun], scores: Mapping[str, Score] | None, total: Score | None
) -> str:
    """Everything as one JSON document, for diffing between models."""
    clips = []
    for run in runs:
        entry: dict[str, Any] = {
            "clip": run.clip.name,
            "frames": run.frames,
            "events": [e.to_dict() for e in run.events],
            "timings": run.timings,
        }
        if scores is not None:
            entry["score"] = scores[run.clip.name].to_dict()
        clips.append(entry)
    document: dict[str, Any] = {"clips": clips}
    if total is not None:
        document["total"] = total.to_dict()
    return json.dumps(document, indent=2)
