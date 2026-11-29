"""FallAnalyzer (pure) and the fall_detection plugin, on synthetic tracks.

Geometry: a person 300 px tall standing in a 640x480 frame has hips at
y = 256. Lying on the floor puts the hips near y = 370 (a drop of ~114 px,
over the default 0.3 x 300 = 90 px), torso horizontal.
"""

from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from ipcam import testing
from ipcam.dispatcher import Dispatcher, Route
from ipcam.events import Severity
from ipcam.plugins import PluginContext
from ipcam.plugins._fall import FallAnalyzer, FallEvent, FallKind, Phase
from ipcam.plugins.fall_detection import FallDetection
from ipcam.sdk.annotations import TRACKS, Keypoint, Person, Track
from ipcam.testing import RecordingNotifier, make_person

FPS_STEP = 0.5  # analysis_fps 2

STANDING = (300.0, 100.0, 380.0, 400.0)
ON_FLOOR = (220.0, 340.0, 520.0, 400.0)
CROUCHED = (300.0, 200.0, 380.0, 500.0)  # same upright skeleton, 100 px lower
LOW_SOFA = (200.0, 300.0, 500.0, 360.0)  # lying, hips ~330: a 74 px drop
FLOOR_LEVEL_BED = (220.0, 330.0, 520.0, 390.0)  # lying, hips ~360: a 104 px drop


def standing(box=STANDING) -> Person:
    return make_person(box)


def lying(box=ON_FLOOR) -> Person:
    return make_person(box, pose="lying")


def track(track_id: int, person: Person | None, t: float) -> Track | None:
    if person is None:
        return None
    return Track(track_id=track_id, person=person, first_seen=0.0, last_seen=t, matched=True)


def run(analyzer: FallAnalyzer, script) -> list[tuple[str, int, float]]:
    """Feed ``script(t) -> {track_id: Person | None}`` every 0.5 s; return (kind, id, t)."""
    events: list[FallEvent] = []
    t = 0.0
    while t <= script.end:
        people = script(t)
        tracks = [tr for tid, p in people.items() if (tr := track(tid, p, t)) is not None]
        events += analyzer.update(t, tracks)
        t += FPS_STEP
    return [(e.kind.value, e.track_id, e.time) for e in events]


class Script:
    """Piecewise timeline for one person: ``[(until_t, pose_fn_or_None), ...]``."""

    def __init__(self, *segments, end: float, track_id: int = 1) -> None:
        self.segments = segments
        self.end = end
        self.track_id = track_id

    def person(self, t: float) -> Person | None:
        for until, make in self.segments:
            if t < until:
                return make(t) if callable(make) and make is not None else None
        return None

    def __call__(self, t: float) -> dict[int, Person | None]:
        return {self.track_id: self.person(t)}


def stand(_t):
    return standing()


def fall(_t):
    return lying()


# ---------------------------------------------------------------- the main path


def test_fall_is_suspected_confirmed_and_recovered():
    script = Script((5, stand), (35, fall), (99, stand), end=40)
    events = run(FallAnalyzer(confirm_s=10, recover_s=3), script)
    assert events == [
        ("suspected", 1, 5.0),
        ("confirmed", 1, 15.0),
        ("recovered", 1, 38.0),  # upright from 35 s, for 3 s
    ]


def test_missed_detections_while_down_do_not_reset_the_timer():
    # Lying is detected for 2 s, then the person is not detected at all
    # (occluded, poorly lit): the confirmation still arrives on time.
    script = Script((5, stand), (7, fall), (60, None), end=20)
    assert run(FallAnalyzer(confirm_s=10), script) == [
        ("suspected", 1, 5.0),
        ("confirmed", 1, 15.0),
    ]


def test_unmatched_tracks_do_not_reset_the_timer_either():
    analyzer = FallAnalyzer(confirm_s=10)
    for t in np.arange(0, 5, FPS_STEP):
        analyzer.update(t, [track(1, standing(), t)])
    assert analyzer.update(5.0, [track(1, lying(), 5.0)])[0].kind is FallKind.SUSPECTED
    kept = Track(track_id=1, person=lying(), first_seen=0, last_seen=5, matched=False)
    for t in np.arange(5.5, 15, FPS_STEP):
        assert analyzer.update(t, [kept]) == []  # tracker kept it while missing
    assert analyzer.update(15.0, [kept])[0].kind is FallKind.CONFIRMED


# ---------------------------------------------------------------- look-alikes


def test_sitting_or_crouching_down_quickly_is_not_a_fall():
    # The hips drop 100 px in half a second, but the torso stays upright.
    script = Script((5, stand), (30, lambda _t: standing(CROUCHED)), end=30)
    analyzer = FallAnalyzer()
    assert run(analyzer, script) == []
    assert analyzer._tracks[1].last_drop is not None  # a drop was seen; posture ruled it out
    assert analyzer.phase(1) is Phase.UPRIGHT


def slow_lie_down(t: float) -> Person:
    """Sit down over 4 s (hips 256 -> 330, torso upright), then lie on the sofa."""
    if t < 9:
        offset = 74 * min(1.0, (t - 5) / 4)
        x1, y1, x2, y2 = STANDING
        return standing((x1, y1 + offset, x2, y2 + offset))
    return lying(LOW_SOFA)


def test_lying_down_slowly_is_not_a_fall():
    # The hips never drop 90 px within 1.5 s, so the lying posture that follows
    # is not suspicious.
    analyzer = FallAnalyzer()
    assert run(analyzer, Script((5, stand), (60, slow_lie_down), end=40)) == []
    assert analyzer._tracks[1].last_drop is None  # never a sudden drop
    assert analyzer.is_lying(analyzer.posture(lying(LOW_SOFA)))  # though they did lie down


def test_flopping_onto_a_low_sofa_is_not_a_fall_when_the_drop_is_small():
    # Fast, but the hips only drop 74 px (< 0.3 x 300) onto a raised sofa.
    script = Script((5, stand), (60, lambda _t: lying(LOW_SOFA)), end=30)
    analyzer = FallAnalyzer()
    assert run(analyzer, script) == []
    assert analyzer._tracks[1].last_drop is None


def test_known_false_alarm_dropping_quickly_onto_a_floor_level_bed():
    # Documented limitation: lying down fast at floor level looks like a fall.
    script = Script((5, stand), (60, lambda _t: lying(FLOOR_LEVEL_BED)), end=20)
    assert [kind for kind, *_ in run(FallAnalyzer(confirm_s=10), script)] == [
        "suspected",
        "confirmed",
    ]


def test_someone_first_seen_lying_is_not_a_fall():
    # No upright height to measure a drop against (e.g. already in bed).
    assert run(FallAnalyzer(), Script((60, fall), end=30)) == []


def test_getting_up_after_a_suspicion_ends_it_quietly():
    script = Script((5, stand), (7, fall), (60, stand), end=30)
    analyzer = FallAnalyzer(confirm_s=10, recover_s=3)
    assert run(analyzer, script) == [("suspected", 1, 5.0)]  # no confirmed, no recovered
    assert analyzer.phase(1) is Phase.UPRIGHT


# ---------------------------------------------------------------- several people


def test_two_people_one_falls():
    faller = Script((5, stand), (60, fall), end=20, track_id=1)
    bystander = Script((60, lambda _t: standing((50.0, 100.0, 130.0, 400.0))), end=20, track_id=2)

    def both(t):
        return {**faller(t), **bystander(t)}

    both.end = 20
    analyzer = FallAnalyzer(confirm_s=10)
    assert run(analyzer, both) == [("suspected", 1, 5.0), ("confirmed", 1, 15.0)]
    assert analyzer.phase(2) is Phase.UPRIGHT


# ---------------------------------------------------------------- details


def test_posture_falls_back_to_the_box_without_shoulders():
    analyzer = FallAnalyzer()
    blind = lying()
    scores = blind.keypoint_scores.copy()
    scores[[Keypoint.LEFT_SHOULDER, Keypoint.RIGHT_SHOULDER]] = 0.0
    no_shoulders = Person(box=blind.box, score=1.0, keypoints=blind.keypoints.copy(),
                          keypoint_scores=scores)  # fmt: skip
    posture = analyzer.posture(no_shoulders)
    assert posture.torso_angle is None
    assert posture.wide
    assert analyzer.is_lying(posture)
    assert not analyzer.is_upright(posture)


def test_posture_of_a_degenerate_skeleton():
    flat = Person(box=(0, 0, 10, 20), score=1.0, keypoints=np.zeros((17, 2), np.float32),
                  keypoint_scores=np.ones(17, np.float32))  # fmt: skip
    posture = FallAnalyzer().posture(flat)
    assert posture.torso_angle is None  # shoulders on the hips: no direction
    assert posture.hip_y == 0.0
    invisible = make_person(STANDING, keypoint_score=0.0)
    assert FallAnalyzer().posture(invisible).hip_y is None


def test_forgets_tracks_unseen_for_forget_s_and_reset():
    analyzer = FallAnalyzer(forget_s=10)
    analyzer.update(0, [track(1, standing(), 0)])
    assert analyzer.phase(1) is Phase.UPRIGHT
    analyzer.update(11, [])
    assert analyzer.phase(1) is None
    analyzer.update(12, [track(2, standing(), 12)])
    analyzer.reset()
    assert analyzer.phase(2) is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"confirm_s": 0}, "confirm_s"),
        ({"drop_fraction": -1}, "drop_fraction"),
        ({"recover_s": -1}, "recover_s"),
        ({"lying_angle_deg": 20, "upright_angle_deg": 30}, "upright_angle_deg"),
        ({"lying_angle_deg": 120}, "lying_angle_deg"),
        ({"keypoint_min_score": 2}, "keypoint_min_score"),
    ],
)
def test_rejects_invalid_options(kwargs, message):
    with pytest.raises(ValueError, match=message):
        FallAnalyzer(**kwargs)


# ---------------------------------------------------------------- plugin


def fall_frames(*, recover: bool = True) -> list:
    script = Script((5, stand), (20, fall), (99, stand), end=30 if recover else 18)
    frames, t = [], 0.0
    while t <= script.end:
        person = script.person(t)
        tracks = () if person is None else (track(7, person, t),)
        frames.append(testing.make_frame(t, annotations={TRACKS: tracks}))
        t += FPS_STEP
    return frames


def test_plugin_emits_fall_events_with_severity_and_track():
    context = PluginContext("hall", "Hall", "fall_detection", tz=ZoneInfo("Asia/Bangkok"))
    plugin = FallDetection(context, confirm_s=10, recover_s=3)
    events = [e for f in fall_frames() for e in plugin.process(f)]
    assert [(e.type, e.severity) for e in events] == [
        ("fall.suspected", Severity.WARNING),
        ("fall.confirmed", Severity.CRITICAL),
        ("fall.recovered", Severity.INFO),
    ]
    suspected, confirmed, recovered = events
    assert suspected.title == "Possible fall: Hall"
    assert confirmed.title == "Fall: still down: Hall"
    assert confirmed.message == "Down for 10 s (person 7), at 15:00."  # T0 08:00 UTC + 15 s
    assert confirmed.data == {"track_id": 7, "down_s": 10.0}
    assert {e.subject for e in events} == {"track:7"}
    assert recovered.data["down_s"] == 18.0
    assert all(e.snapshot for e in events)
    assert confirmed.time - suspected.time == timedelta(seconds=10)


class TestFallDetectionContract(testing.PluginContract):
    component = FallDetection
    name = "fall_detection"
    invalid_options = ({"confirm_s": 0}, {"recover_s": -1})

    def frames(self):
        return fall_frames(recover=False)

    def test_the_contract_frames_produce_events(self):
        assert sum(len(events) for _, events in self._run()) == 2


def test_frames_without_visible_hips_are_harmless():
    invisible = make_person(STANDING, keypoint_score=0.0)
    script = Script((5, stand), (60, lambda _t: invisible), end=15)
    assert run(FallAnalyzer(), script) == []


def test_two_people_falling_within_the_cooldown_both_alert(clock):
    context = PluginContext("hall", "Hall", "fall_detection", tz=ZoneInfo("UTC"))
    plugin = FallDetection(context, confirm_s=10)
    phone = RecordingNotifier()
    dispatcher = Dispatcher([Route("phone", phone)], monotonic=clock, sleep=clock.sleep)
    alice, bob = (100.0, 100.0, 180.0, 400.0), (400.0, 100.0, 480.0, 400.0)
    t = 0.0
    while t <= 30:
        people = {1: standing(alice) if t < 5 else lying((20.0, 340.0, 320.0, 400.0)),
                  2: standing(bob) if t < 8 else lying((380.0, 340.0, 620.0, 400.0))}  # fmt: skip
        tracks = tuple(track(i, p, t) for i, p in people.items())
        for event in plugin.process(testing.make_frame(t, annotations={TRACKS: tracks})):
            dispatcher.dispatch(event)
        clock.now += FPS_STEP
        t += FPS_STEP
    confirmed = [e.subject for e in phone.sent if e.type == "fall.confirmed"]
    assert confirmed == ["track:1", "track:2"]  # 3 s apart, inside the 30 s cooldown
