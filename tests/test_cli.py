import io
import logging
import os
import signal
import textwrap
import threading

import pytest

import ipcam
from ipcam import cli
from ipcam.cli import load_test_snapshot, main


@pytest.fixture(autouse=True)
def restore_root_logger():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    monkeypatch.setenv("IPCAM_TEST_LOGGER", "ipcam.test-alerts")
    path = tmp_path / "config.yaml"
    path.write_text(
        textwrap.dedent(
            """
            version: 1
            notifiers:
              main:
                type: log
                logger: ${IPCAM_TEST_LOGGER}
              urgent-only:
                type: log
                min_severity: critical
            """
        )
    )
    return path


def run(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(argv), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_version_flag_prints_package_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"ipcam {ipcam.__version__}"


def test_command_is_required(capsys):
    with pytest.raises(SystemExit) as exc:
        main([])
    assert exc.value.code == 2
    assert "required" in capsys.readouterr().err


def test_plugins_lists_notifiers():
    code, out, _ = run("plugins")
    assert code == 0
    assert "notifiers:\n  homeassistant\n  log\n  ntfy\n  telegram\n" in out
    assert "detectors:\n  motion\n" in out


def test_check_config_ok(config_file):
    code, out, _ = run("-c", str(config_file), "check-config")
    assert code == 0
    assert "config OK" in out
    assert "notifiers: main, urgent-only" in out


def test_config_path_from_env(config_file, monkeypatch):
    monkeypatch.setenv("IPCAM_CONFIG", str(config_file))
    assert run("check-config")[0] == 0


def test_config_error_exit_code_2(tmp_path):
    code, _, err = run("-c", str(tmp_path / "missing.yaml"), "check-config")
    assert code == 2
    assert err.startswith("error: cannot read config")


def test_test_notify_all_routes(config_file, capsys):
    code, out, _ = run("-c", str(config_file), "test-notify")
    assert code == 0
    assert "ok      main" in out
    assert "ok      urgent-only" in out
    log = capsys.readouterr().err
    assert "test.notification" in log
    # Values from ${ENV} are redacted in logs, even harmless ones like a logger name.
    assert "ipcam.test-alerts" not in log


def test_test_notify_reports_skipped_routes(config_file):
    code, out, _ = run("-c", str(config_file), "test-notify", "--severity", "info")
    assert code == 0
    assert "skipped urgent-only (min_severity above info)" in out


def test_test_notify_selected_notifier_without_snapshot(config_file, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "ipcam.notifiers.log.LogNotifier.send", lambda self, event: sent.append(event)
    )
    code, out, _ = run("-c", str(config_file), "test-notify", "--notifier", "main", "--no-snapshot")
    assert code == 0
    assert "urgent-only" not in out
    assert sent[0].snapshot is None


def test_test_notify_attaches_bundled_snapshot(config_file, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "ipcam.notifiers.log.LogNotifier.send", lambda self, event: sent.append(event)
    )
    run("-c", str(config_file), "test-notify")
    assert sent[0].snapshot == load_test_snapshot()
    assert sent[0].snapshot.startswith(b"\xff\xd8")


def test_test_notify_failure_exit_code(config_file, monkeypatch):
    def fail(self, event):
        raise cli.ConfigError("unused")  # any non-NotificationError → contained by dispatcher

    monkeypatch.setattr("ipcam.notifiers.log.LogNotifier.send", fail)
    code, out, _ = run("-c", str(config_file), "test-notify")
    assert code == 1
    assert "FAILED  main: unexpected ConfigError" in out


def test_test_notify_without_notifiers(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("version: 1\n")
    code, out, _ = run("-c", str(path), "test-notify")
    assert code == 1
    assert "no notifiers configured" in out


def test_invalid_severity_argument(config_file, capsys):
    with pytest.raises(SystemExit):
        main(["-c", str(config_file), "test-notify", "--severity", "loud"])
    assert "invalid parse value" in capsys.readouterr().err


# ---------------------------------------------------------------- run command


@pytest.fixture
def run_config(tmp_path):
    path = tmp_path / "run.yaml"
    path.write_text(
        "version: 1\n"
        "notifiers:\n  log: {type: log}\n"
        "api:\n  token: test-token-0123456789\n  port: 8123\n"
    )
    return path


def test_check_config_lists_cameras(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("version: 1\ncameras:\n  cam: {source: {url: x}}\n")
    code, out, _ = run("-c", str(path), "check-config")
    assert code == 0
    assert "cameras: cam" in out


def test_run_serves_api_then_stops_runtime(run_config, monkeypatch):
    served = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: served.update(app=app, **kw))
    stopped = []
    monkeypatch.setattr(cli.Runtime, "stop", lambda self: stopped.append(True))
    code, out, _ = run("-c", str(run_config), "run")
    assert code == 0
    assert "API on http://0.0.0.0:8123 (docs: /docs)" in out
    assert served["port"] == 8123
    assert served["log_config"] is None
    assert served["access_log"] is False
    assert served["app"].title == "ipcam"
    assert stopped == [True]


def test_run_without_api_waits_for_signal(tmp_path, monkeypatch):
    path = tmp_path / "noapi.yaml"
    path.write_text("version: 1\n")
    waited = []
    monkeypatch.setattr(cli, "_wait_for_signal", lambda: waited.append(True))
    assert run("-c", str(path), "run")[0] == 0
    assert waited == [True]


def test_run_stops_runtime_even_if_server_fails(run_config, monkeypatch):
    def boom(app, **kw):
        msg = "port in use"
        raise OSError(msg)

    monkeypatch.setattr(cli.uvicorn, "run", boom)
    stopped = []
    monkeypatch.setattr(cli.Runtime, "stop", lambda self: stopped.append(True))
    with pytest.raises(OSError, match="port in use"):
        run("-c", str(run_config), "run")
    assert stopped == [True]


def test_wait_for_signal_returns_on_sigterm():
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
    timer = threading.Timer(0.05, os.kill, (os.getpid(), signal.SIGTERM))
    try:
        timer.start()
        cli._wait_for_signal()  # returns once the handler sets the event
    finally:
        timer.cancel()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def test_check_config_warns_about_short_secrets(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text(
        "version: 1\n"
        "notifiers:\n"
        "  n: {type: ntfy, topic: '${NTFY_TOPIC}', token: '${NTFY_TOKEN}'}\n"
    )
    monkeypatch.setenv("NTFY_TOPIC", "short-topic")  # not secret-named: no warning
    monkeypatch.setenv("NTFY_TOKEN", "tk_short")
    monkeypatch.setenv("UNUSED_PASSWORD", "x")  # not used by the config
    code, out, _ = run("-c", str(path), "check-config")
    assert code == 0
    assert "warning: NTFY_TOKEN is shorter than 12 characters" in out
    assert "NTFY_TOPIC" not in out.split("config OK")[1]
    assert "UNUSED_PASSWORD" not in out
