import io
import logging
import textwrap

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
