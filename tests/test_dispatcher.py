import logging

import pytest

from conftest import fatal, make_event, retryable
from ipcam.dispatcher import DEFAULT_COOLDOWNS, Dispatcher, Route
from ipcam.events import Severity
from ipcam.testing import RecordingNotifier


def make_dispatcher(clock, *routes: Route, **kwargs) -> Dispatcher:
    return Dispatcher(routes, monotonic=clock, sleep=clock.sleep, **kwargs)


def test_delivers_to_all_matching_routes(clock):
    a, b = RecordingNotifier(), RecordingNotifier()
    d = make_dispatcher(clock, Route("a", a), Route("b", b))
    event = make_event()
    result = d.dispatch(event)
    assert result.delivered == ("a", "b")
    assert a.sent == [event]
    assert b.sent == [event]
    assert not result.failed
    assert not result.suppressed


def test_min_severity_filters_routes(clock):
    loud, quiet = RecordingNotifier(), RecordingNotifier()
    d = make_dispatcher(
        clock, Route("loud", loud), Route("quiet", quiet, min_severity=Severity.CRITICAL)
    )
    result = d.dispatch(make_event(severity=Severity.WARNING))
    assert result.delivered == ("loud",)
    assert result.skipped == ("quiet",)
    assert quiet.sent == []


def test_cooldown_suppresses_repeat_of_same_key(clock):
    n = RecordingNotifier()
    d = make_dispatcher(clock, Route("n", n))
    d.dispatch(make_event())
    clock.now += DEFAULT_COOLDOWNS[Severity.CRITICAL] - 1
    assert d.dispatch(make_event()).suppressed
    clock.now += 1
    assert not d.dispatch(make_event()).suppressed
    assert len(n.sent) == 2


def test_cooldown_is_per_key(clock):
    n = RecordingNotifier()
    d = make_dispatcher(clock, Route("n", n))
    d.dispatch(make_event())
    assert not d.dispatch(make_event(camera="kitchen")).suppressed
    assert not d.dispatch(make_event(type="fall.recovered")).suppressed


def test_cooldown_per_severity_is_configurable(clock):
    n = RecordingNotifier()
    d = make_dispatcher(clock, Route("n", n), cooldowns={Severity.INFO: 10})
    d.dispatch(make_event(severity=Severity.INFO))
    clock.now += 10
    assert not d.dispatch(make_event(severity=Severity.INFO)).suppressed


def test_force_bypasses_cooldown(clock):
    n = RecordingNotifier()
    d = make_dispatcher(clock, Route("n", n))
    d.dispatch(make_event())
    assert d.dispatch(make_event(), force=True).delivered == ("n",)


def test_failed_delivery_does_not_start_cooldown(clock):
    n = RecordingNotifier([fatal()])
    d = make_dispatcher(clock, Route("n", n))
    assert d.dispatch(make_event()).failed == {"n": "bad request"}
    assert d.dispatch(make_event()).delivered == ("n",)


def test_failed_retry_restores_previous_cooldown(clock):
    n = RecordingNotifier([None, fatal()])
    d = make_dispatcher(clock, Route("n", n))
    d.dispatch(make_event())  # delivered at t0
    clock.now += 100
    d.dispatch(make_event(), force=True)  # fails: cooldown must still run from t0
    clock.now = 1000.0 + DEFAULT_COOLDOWNS[Severity.CRITICAL] - 1
    assert d.dispatch(make_event()).suppressed


def test_no_matching_route_does_not_start_cooldown(clock):
    n = RecordingNotifier()
    d = make_dispatcher(clock, Route("n", n, min_severity=Severity.CRITICAL))
    assert d.dispatch(make_event(severity=Severity.INFO)).skipped == ("n",)
    d2_event = make_event(severity=Severity.INFO)
    assert not d.dispatch(d2_event).suppressed


def test_retries_retryable_errors_with_backoff(clock):
    n = RecordingNotifier([retryable(), retryable()])
    d = make_dispatcher(clock, Route("n", n), retries=2, backoff_s=1.5)
    assert d.dispatch(make_event()).delivered == ("n",)
    assert clock.sleeps == [1.5, 3.0]


def test_gives_up_after_retries(clock):
    n = RecordingNotifier([retryable("down")] * 3)
    d = make_dispatcher(clock, Route("n", n), retries=2)
    assert d.dispatch(make_event()).failed == {"n": "down"}
    assert len(clock.sleeps) == 2


def test_non_retryable_error_is_not_retried(clock):
    n = RecordingNotifier([fatal(), None])
    d = make_dispatcher(clock, Route("n", n))
    assert d.dispatch(make_event()).failed == {"n": "bad request"}
    assert clock.sleeps == []


def test_unexpected_exception_is_contained_and_message_hidden(clock, caplog):
    secret = "https://api.example/botSECRET/send"
    broken = RecordingNotifier([RuntimeError(secret)])
    ok = RecordingNotifier()
    d = make_dispatcher(clock, Route("broken", broken), Route("ok", ok))
    with caplog.at_level(logging.ERROR):
        result = d.dispatch(make_event())
    assert result.failed == {"broken": "unexpected RuntimeError"}
    assert result.delivered == ("ok",)
    assert "SECRET" not in caplog.text


def test_total_failure_logs_critical(clock, caplog):
    d = make_dispatcher(clock, Route("n", RecordingNotifier([fatal()])))
    with caplog.at_level(logging.CRITICAL):
        d.dispatch(make_event())
    assert "reached NO notifier" in caplog.text


def test_no_routes(clock):
    result = make_dispatcher(clock).dispatch(make_event())
    assert result.delivered == ()
    assert not result.failed


def test_rejects_duplicate_route_names(clock):
    with pytest.raises(ValueError, match="duplicate"):
        make_dispatcher(clock, Route("x", RecordingNotifier()), Route("x", RecordingNotifier()))


@pytest.mark.parametrize("kwargs", [{"retries": -1}, {"backoff_s": -0.1}])
def test_rejects_negative_retry_settings(clock, kwargs):
    with pytest.raises(ValueError, match=">= 0"):
        make_dispatcher(clock, **kwargs)


def test_close_closes_notifiers(clock):
    a, b = RecordingNotifier(), RecordingNotifier()
    make_dispatcher(clock, Route("a", a), Route("b", b)).close()
    assert a.closed
    assert b.closed


def test_only_restricts_delivery_to_named_routes(clock):
    a, b = RecordingNotifier(), RecordingNotifier()
    d = make_dispatcher(clock, Route("a", a), Route("b", b, min_severity=Severity.CRITICAL))
    result = d.dispatch(make_event(severity=Severity.INFO), only=["b"])
    assert result.delivered == ()
    assert result.skipped == ("b",)  # only candidates count as skipped
    assert a.sent == []


def test_only_rejects_unknown_routes(clock):
    d = make_dispatcher(clock, Route("a", RecordingNotifier()))
    with pytest.raises(ValueError, match="unknown notifier"):
        d.dispatch(make_event(), only=["a", "zzz"])


def test_cooldown_is_per_subject(clock):
    n = RecordingNotifier()
    d = make_dispatcher(clock, Route("n", n))
    alice = make_event(subject="track:1")
    bob = make_event(subject="track:2")
    assert d.dispatch(alice).delivered == ("n",)
    assert d.dispatch(bob).delivered == ("n",)  # another person: not suppressed
    assert d.dispatch(make_event(subject="track:1")).suppressed  # same person again
    assert len(n.sent) == 2
