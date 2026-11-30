"""FallAnalyzer (pure), its heuristic scorer and the fall_detection plugin, on synthetic tracks.

Geometry: a person standing in a 300 px tall box has hips at y = 256 and
``H`` = 300. Every cue is a fraction of ``H``. Lying on the floor
(``ON_FLOOR``, 300 x 60) loses 0.8 H of box height and top edge and drops
the hips ~0.38 H: a collapse score of ~0.66, well over 0.3.
"""

from datetime import timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from ipcam import testing
from ipcam.dispatcher import Dispatcher, Route
from ipcam.events import Severity
from ipcam.plugins import PluginContext
from ipcam.plugins._fall import (
    Evidence,
    FallAnalyzer,
    FallEvent,
    FallKind,
    HeuristicScorer,
    Observation,
    Phase,
)
from ipcam.plugins.fall_detection import FallDetection
from ipcam.sdk.annotations import TRACKS, Keypoint, Person, Track
from ipcam.testing import RecordingNotifier, make_person

FPS_STEP = 0.5  # analysis_fps 2
FRAME = (640, 480)
IMAGE = np.zeros((480, 640, 3), np.uint8)  # room for the synthetic boxes, off the edges


def frame(t: float, tracks) -> object:
    return testing.make_frame(t, image=IMAGE, annotations={TRACKS: tuple(tracks)})


STANDING = (300.0, 100.0, 380.0, 400.0)
ON_FLOOR = (220.0, 340.0, 520.0, 400.0)
CROUCHED = (300.0, 200.0, 380.0, 500.0)  # same upright skeleton, 100 px lower
KNEELING = (290.0, 235.0, 390.0, 400.0)  # torso upright, 0.55 H: above floor level
SITTING_ON_FLOOR = (290.0, 280.0, 390.0, 400.0)  # torso upright, 0.4 H: floor level
ON_A_CHAIR = (290.0, 220.0, 390.0, 400.0)  # torso upright, 0.6 H
CURLED_UP = (300.0, 250.0, 400.0, 370.0)  # compact, 0.4 H, torso not horizontal
LOW_SOFA = (200.0, 300.0, 500.0, 360.0)  # lying on a raised sofa
FLOOR_LEVEL_BED = (220.0, 330.0, 520.0, 390.0)
END_ON = (260.0, 300.0, 420.0, 400.0)  # fell toward the camera: short, wide box
FROM_ABOVE = (220.0, 230.0, 520.0, 300.0)  # lying; the hips barely moved in the image


def standing(box=STANDING) -> Person:
    return make_person(box)


def lying(box=ON_FLOOR) -> Person:
    return make_person(box, pose="lying")


def track(track_id: int, person: Person | None, t: float, first_seen: float = 0.0) -> Track | None:
    if person is None:
        return None
    return Track(track_id=track_id, person=person, first_seen=first_seen, last_seen=t, matched=True)


def run(analyzer: FallAnalyzer, script, frame_size=FRAME) -> list[tuple[str, int, float]]:
    """Feed ``script(t) -> {track_id: Person | None}`` every 0.5 s; return (kind, id, t)."""
    events: list[FallEvent] = []
    t = 0.0
    while t <= script.end:
        people = script(t)
        tracks = [tr for tid, p in people.items() if (tr := track(tid, p, t)) is not None]
        events += analyzer.update(t, tracks, frame_size)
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
                return make(t) if make is not None else None
        return None

    def __call__(self, t: float) -> dict[int, Person | None]:
        return {self.track_id: self.person(t)}


def stand(_t):
    return standing()


def fall(_t):
    return lying()


def pose(box, kind="standing"):
    return lambda _t: make_person(box, pose=kind)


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


# ---------------------------------------------------------------- live-session root causes


def test_seen_from_above_the_box_collapses_though_the_hips_barely_drop():
    # Root cause 1: the hips move 0.03 H in the image; height and head drop do the work.
    script = Script((5, stand), (60, pose(FROM_ABOVE, "lying")), end=16)
    analyzer = FallAnalyzer(confirm_s=10)
    scorer = HeuristicScorer()
    hip_drop = scorer.posture(lying(FROM_ABOVE)).hip_y - scorer.posture(standing()).hip_y
    assert hip_drop < 0.1 * 300
    assert run(analyzer, script) == [("suspected", 1, 5.0), ("confirmed", 1, 15.0)]


def test_a_fall_toward_the_camera_keeps_the_torso_vertical_but_the_box_wide_and_low():
    # Root cause 2: the 2D torso angle stays ~0 deg; it must not overrule the box.
    scorer = HeuristicScorer()
    end_on = scorer.posture(make_person(END_ON))
    assert end_on.torso_angle == pytest.approx(0, abs=1)
    assert scorer.lying_cues(end_on, scale=300) == 2  # wide and low
    script = Script((5, stand), (60, pose(END_ON)), end=16)
    assert run(FallAnalyzer(confirm_s=10), script) == [
        ("suspected", 1, 5.0),
        ("confirmed", 1, 15.0),
    ]


def test_collapse_then_vanished_in_place_is_suspicious():
    # Root cause 3: the detector loses the person right after the collapse.
    crumpled = (300.0, 220.0, 400.0, 400.0)  # 0.6 H, not yet down
    script = Script((5, stand), (5.5, pose(crumpled)), (99, None), end=20)
    events = run(FallAnalyzer(confirm_s=10, vanish_s=3), script)
    assert events == [("suspected", 1, 8.0), ("confirmed", 1, 15.0)]  # timed from the collapse


def test_vanishing_at_the_frame_edge_is_leaving_not_falling():
    at_edge = (560.0, 250.0, 640.0, 400.0)
    script = Script((5, lambda _t: standing((560.0, 100.0, 640.0, 400.0))),
                    (5.5, pose(at_edge)), (99, None), end=20)  # fmt: skip
    assert run(FallAnalyzer(), script) == []


def test_vanishing_without_a_collapse_is_nothing():
    script = Script((5, stand), (99, None), end=20)
    assert run(FallAnalyzer(), script) == []


def vanish_with(other: Person, other_first_seen: float) -> list:
    """Track 1 collapses at 5 s and vanishes; track 2 is at the spot from 5.5 s."""
    analyzer = FallAnalyzer(vanish_s=3)
    events = []
    for t in np.arange(0, 12, FPS_STEP):
        tracks = []
        if t < 5:
            tracks.append(track(1, standing(), t))
        elif t == 5:
            tracks.append(track(1, make_person((300.0, 220.0, 400.0, 400.0)), t))
        if t >= other_first_seen:
            tracks.append(track(2, other, t, first_seen=other_first_seen))
        events += analyzer.update(float(t), tracks, FRAME)
    return [(e.kind.value, e.track_id) for e in events]


def test_vanishing_where_someone_known_stands_is_a_duplicate_box_not_a_fall():
    # The live slow lie-down: a wide duplicate box collapsed and vanished
    # while the person's real track went on at the same spot.
    assert vanish_with(standing((310.0, 120.0, 390.0, 400.0)), other_first_seen=0.0) == []


def test_someone_new_at_the_spot_may_be_the_fallen_person_re_detected():
    assert vanish_with(lying(), other_first_seen=6.0) == [("suspected", 1)]


# ---------------------------------------------------------------- look-alikes


def test_sitting_or_crouching_down_quickly_is_not_a_fall():
    # The hips drop 100 px in half a second, but the box keeps its height.
    script = Script((5, stand), (30, pose(CROUCHED)), end=30)
    analyzer = FallAnalyzer()
    assert run(analyzer, script) == []
    assert analyzer.phase(1) is Phase.UPRIGHT


def test_getting_down_in_two_steps_is_not_a_fall():
    # The live slow lie-down: kneel fast (a collapse, but above floor level),
    # lie down only seconds later (down, but no sudden drop from standing).
    analyzer = FallAnalyzer()
    script = Script((5, stand), (8, pose(KNEELING)), (60, fall), end=30)
    events = []
    t = 0.0
    collapsing = []
    while t <= script.end:
        events += analyzer.update(t, [track(1, script.person(t), t)], FRAME)
        evidence = analyzer.evidence(1)
        collapsing.append((t, evidence.collapsing, evidence.down))
        t += FPS_STEP
    assert events == []
    assert (5.0, True, False) in collapsing  # knelt fast: not down
    assert analyzer.evidence(1).down  # though they did lie down


def test_curled_up_on_the_floor_after_a_collapse_is_a_fall():
    # The live second fall in a3: torso ~30 deg, compact box, at 0.4 H. Not
    # lying, but down; and never upright while curled, however long it lasts
    # (the yardstick H stays the standing height, not the curled one).
    script = Script((5, stand), (40, pose(CURLED_UP)), (99, stand), end=50)
    events = run(FallAnalyzer(confirm_s=10, recover_s=3), script)
    assert events == [("suspected", 1, 5.0), ("confirmed", 1, 15.0), ("recovered", 1, 43.0)]


def test_sitting_down_fast_on_a_chair_is_not_a_fall():
    analyzer = FallAnalyzer()
    assert run(analyzer, Script((5, stand), (60, pose(ON_A_CHAIR)), end=30)) == []
    assert analyzer.evidence(1).upright  # sitting up, clear of the floor


def test_known_look_alike_sitting_down_fast_on_the_floor():
    # Down at floor level within a second: suspected. Getting up clears it.
    script = Script((5, stand), (8, pose(SITTING_ON_FLOOR)), (99, stand), end=30)
    assert run(FallAnalyzer(confirm_s=10, recover_s=3), script) == [("suspected", 1, 5.0)]


def test_confirmation_waits_for_someone_getting_up():
    # Up at 13.5 s; confirm_s would fire at 15 s, mid-way through recover_s.
    script = Script((5, stand), (13.5, fall), (99, stand), end=30)
    analyzer = FallAnalyzer(confirm_s=10, recover_s=3)
    assert run(analyzer, script) == [("suspected", 1, 5.0)]
    down_again = Script((5, stand), (13.5, fall), (14.5, stand), (99, fall), end=30)
    assert [k for k, *_ in run(FallAnalyzer(confirm_s=10, recover_s=3), down_again)] == [
        "suspected",
        "confirmed",
    ]


def test_a_box_cut_off_by_the_frame_edge_is_no_evidence():
    scorer = HeuristicScorer()
    sliver = make_person((600.0, 300.0, 640.0, 400.0))  # someone walking out at the side
    history = [Observation(t, standing()) for t in (0.0, 0.5, 1.0)]
    inside = scorer.evidence([*history, Observation(1.5, sliver)])
    cut_off = scorer.evidence([*history, Observation(1.5, sliver, at_edge=True)])
    assert inside.collapsing
    assert inside.down
    assert not cut_off.collapsing
    assert not cut_off.down


@pytest.mark.parametrize("box", [LOW_SOFA, FLOOR_LEVEL_BED])
def test_known_false_alarm_lying_down_fast(box):
    # Documented limitation: flopping onto a sofa or a floor-level bed is a
    # standing-to-lying collapse; from a raised camera, furniture height is
    # not measurable.
    script = Script((5, stand), (60, pose(box, "lying")), end=20)
    assert [kind for kind, *_ in run(FallAnalyzer(confirm_s=10), script)] == [
        "suspected",
        "confirmed",
    ]


def test_someone_first_seen_lying_is_not_a_fall():
    # No upright height to measure a collapse against (e.g. already in bed).
    analyzer = FallAnalyzer()
    assert run(analyzer, Script((60, fall), end=30)) == []
    assert analyzer.evidence(1).collapse is None


def test_getting_up_after_a_suspicion_ends_it_quietly():
    script = Script((5, stand), (7, fall), (60, stand), end=30)
    analyzer = FallAnalyzer(confirm_s=10, recover_s=3)
    assert run(analyzer, script) == [("suspected", 1, 5.0)]  # no confirmed, no recovered
    assert analyzer.phase(1) is Phase.UPRIGHT


def test_leaning_while_getting_up_does_not_restart_the_recovery_clock():
    leaning = (290.0, 160.0, 390.0, 400.0)  # neither upright nor lying

    def lean(_t):
        person = standing(leaning)
        keypoints = person.keypoints.copy()
        keypoints[[Keypoint.LEFT_SHOULDER, Keypoint.RIGHT_SHOULDER], 0] += 100  # ~35 deg
        return Person(box=leaning, score=1.0, keypoints=keypoints,
                      keypoint_scores=person.keypoint_scores)  # fmt: skip

    script = Script((5, stand), (8, fall), (9, stand), (9.5, lean), (99, stand), end=30)
    analyzer = FallAnalyzer(confirm_s=10, recover_s=3)
    assert run(analyzer, script) == [("suspected", 1, 5.0)]
    assert analyzer.phase(1) is Phase.UPRIGHT  # back by 12 s, before the 15 s confirmation


def test_lying_again_restarts_the_recovery_clock():
    # Up at 8 s would recover at 14 s; down again at 10-11 s restarts the clock.
    down_again = Script((5, stand), (8, fall), (10, stand), (11, fall), (99, stand), end=30)
    events = run(FallAnalyzer(confirm_s=5, recover_s=6), down_again)
    assert events == [("suspected", 1, 5.0), ("confirmed", 1, 10.0), ("recovered", 1, 17.0)]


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


# ---------------------------------------------------------------- a swappable scorer


class ScriptedScorer:
    """Stands in for a learned classifier: evidence by time."""

    history_s = 1.0

    def __init__(self, falls_at: float) -> None:
        self.falls_at = falls_at
        self.lengths: list[int] = []

    def evidence(self, history):
        self.lengths.append(len(history))
        now = history[-1].time
        down = now >= self.falls_at
        return Evidence(collapsing=now == self.falls_at, down=down, upright=not down)


def test_the_scorer_is_swappable():
    scorer = ScriptedScorer(falls_at=3.0)
    analyzer = FallAnalyzer(scorer, confirm_s=5)
    for t in np.arange(0, 10, FPS_STEP):
        events = analyzer.update(float(t), [track(1, standing(), float(t))])
        if events:
            assert [(e.kind, e.time) for e in events] in (
                [(FallKind.SUSPECTED, 3.0)],
                [(FallKind.CONFIRMED, 8.0)],
            )
    assert analyzer.phase(1) is Phase.CONFIRMED
    assert max(scorer.lengths) == 3  # history trimmed to history_s (1 s at 2 fps)


# ---------------------------------------------------------------- details


def test_posture_without_shoulders():
    scorer = HeuristicScorer()
    blind = lying()
    scores = blind.keypoint_scores.copy()
    scores[[Keypoint.LEFT_SHOULDER, Keypoint.RIGHT_SHOULDER]] = 0.0
    no_shoulders = Person(box=blind.box, score=1.0, keypoints=blind.keypoints.copy(),
                          keypoint_scores=scores)  # fmt: skip
    posture = scorer.posture(no_shoulders)
    assert posture.torso_angle is None
    assert posture.wide
    assert not scorer.is_upright(posture)
    box_only = scorer.posture(make_person(ON_FLOOR, pose="lying", keypoint_score=0.0))
    assert scorer.lying_cues(box_only, scale=None) == 1  # wide: not enough on its own
    assert scorer.lying_cues(box_only, scale=300) == 2  # wide and low


def test_posture_of_a_degenerate_skeleton():
    flat = Person(box=(0, 0, 10, 20), score=1.0, keypoints=np.zeros((17, 2), np.float32),
                  keypoint_scores=np.ones(17, np.float32))  # fmt: skip
    posture = HeuristicScorer().posture(flat)
    assert posture.torso_angle is None  # shoulders on the hips: no direction
    assert posture.hip_y == 0.0
    invisible = make_person(STANDING, keypoint_score=0.0)
    hidden = HeuristicScorer().posture(invisible)
    assert hidden.hip_y is None
    assert hidden.head_y is None


def test_collapse_without_visible_hips_uses_the_box():
    scorer = HeuristicScorer()
    blind_floor = make_person(ON_FLOOR, pose="lying", keypoint_score=0.0)
    history = [Observation(0.0, standing()), Observation(0.5, blind_floor)]
    evidence = scorer.evidence(history)
    assert evidence.collapse == pytest.approx(0.8)  # height and top edge only
    assert evidence.collapsing


def test_forgets_tracks_unseen_for_forget_s_and_reset():
    analyzer = FallAnalyzer(forget_s=10)
    analyzer.update(0, [track(1, standing(), 0)])
    assert analyzer.phase(1) is Phase.UPRIGHT
    analyzer.update(11, [])
    assert analyzer.phase(1) is None
    assert analyzer.evidence(1) is None
    analyzer.update(12, [track(2, standing(), 12)])
    analyzer.reset()
    assert analyzer.phase(2) is None


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"confirm_s": 0}, "confirm_s"),
        ({"vanish_s": 0}, "vanish_s"),
        ({"recover_s": -1}, "recover_s"),
    ],
)
def test_analyzer_rejects_invalid_options(kwargs, message):
    with pytest.raises(ValueError, match=message):
        FallAnalyzer(**kwargs)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"drop_fraction": -1}, "drop_fraction"),
        ({"lying_height": 0}, "lying_height"),
        ({"lying_angle_deg": 20, "upright_angle_deg": 30}, "upright_angle_deg"),
        ({"lying_angle_deg": 120}, "lying_angle_deg"),
        ({"min_lying_cues": 0}, "min_lying_cues"),
        ({"min_lying_cues": 5}, "min_lying_cues"),
        ({"keypoint_min_score": 2}, "keypoint_min_score"),
        ({"drop_fraction": 1}, "drop_fraction"),
        ({"scale_memory_s": 5}, "scale_memory_s"),
    ],
)
def test_scorer_rejects_invalid_options(kwargs, message):
    with pytest.raises(ValueError, match=message):
        HeuristicScorer(**kwargs)


# ---------------------------------------------------------------- plugin


def fall_frames(*, recover: bool = True) -> list:
    script = Script((5, stand), (20, fall), (99, stand), end=30 if recover else 18)
    frames, t = [], 0.0
    while t <= script.end:
        person = script.person(t)
        tracks = () if person is None else (track(7, person, t),)
        frames.append(frame(t, tracks))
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


def test_plugin_passes_the_frame_size_for_the_edge_rule():
    context = PluginContext("hall", "Hall", "fall_detection", tz=ZoneInfo("UTC"))
    plugin = FallDetection(context)
    height, width = testing.make_frame(0).image.shape[:2]
    edge = (width - 80.0, 10.0, float(width), 90.0)
    events = []
    for i in range(30):
        t = i * FPS_STEP
        if t < 5:
            tracks = (track(1, standing((width - 80.0, 0.0, float(width), height - 1.0)), t),)
        elif t == 5:
            tracks = (track(1, make_person(edge), t),)
        else:
            tracks = ()
        events += plugin.process(testing.make_frame(t, annotations={TRACKS: tracks}))
    assert events == []  # collapsed at the edge, then gone: left the view


class TestFallDetectionContract(testing.PluginContract):
    component = FallDetection
    name = "fall_detection"
    invalid_options = ({"confirm_s": 0}, {"recover_s": -1}, {"min_lying_cues": 9})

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
        for event in plugin.process(frame(t, tracks)):
            dispatcher.dispatch(event)
        clock.now += FPS_STEP
        t += FPS_STEP
    confirmed = [e.subject for e in phone.sent if e.type == "fall.confirmed"]
    assert confirmed == ["track:1", "track:2"]  # 3 s apart, inside the 30 s cooldown


class AlwaysCollapsing:
    """A scorer that ignores the frame edge: the analyser's own edge rule still applies."""

    history_s = 1.0

    def evidence(self, history):
        return Evidence(collapsing=True, down=False, upright=False)


@pytest.mark.parametrize(
    ("box", "expected"),
    [((560.0, 250.0, 640.0, 400.0), []), ((300.0, 250.0, 400.0, 400.0), ["suspected"])],
)
def test_vanish_rule_checks_the_frame_edge_whatever_the_scorer(box, expected):
    analyzer = FallAnalyzer(AlwaysCollapsing(), vanish_s=3)
    analyzer.update(0.0, [track(1, make_person(box), 0.0)], FRAME)
    events = [e.kind.value for t in (1.0, 2.0, 3.0) for e in analyzer.update(t, [], FRAME)]
    assert events == expected


def test_someone_known_far_from_the_spot_does_not_block_the_vanish_rule():
    assert vanish_with(standing((10.0, 100.0, 90.0, 400.0)), other_first_seen=0.0) == [
        ("suspected", 1)
    ]
