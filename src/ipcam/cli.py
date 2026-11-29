"""Command-line interface: ``ipcam [-c CONFIG] <command>``."""

import argparse
import json
import os
import re
import signal
import sys
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from importlib.resources import files
from pathlib import Path
from typing import TextIO

import uvicorn

from ipcam import __version__
from ipcam.api import create_app
from ipcam.app import build_dispatcher
from ipcam.config import Config, ConfigError, load_config
from ipcam.events import Event, Severity
from ipcam.logs import setup_logging
from ipcam.registry import Registry
from ipcam.replay import (
    load_labels,
    replay_clip,
    report_json,
    score_runs,
    score_table,
    timing_table,
)
from ipcam.runtime import Runtime
from ipcam.scaffold import ScaffoldError, kinds, plan, write
from ipcam.sources import SourceError

DEFAULT_CONFIG = "config.yaml"
WEAK_SECRET_LENGTH = 12
"""Secrets shorter than this are guessable, and too short to be masked reliably in logs."""
SECRET_NAME = re.compile(r"PASSWORD|TOKEN|SECRET", re.IGNORECASE)
"""Environment variable names that hold secrets."""


def load_test_snapshot() -> bytes:
    """Return the bundled test snapshot JPEG."""
    return files("ipcam").joinpath("assets/test-snapshot.jpg").read_bytes()


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(prog="ipcam", description="Ambient home safety monitoring.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-c",
        "--config",
        type=Path,
        default=Path(os.environ.get("IPCAM_CONFIG", DEFAULT_CONFIG)),
        help=f"config file (default: $IPCAM_CONFIG or {DEFAULT_CONFIG})",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="<command>")

    sub.add_parser("run", help="run the service: cameras, plugins, heartbeat and REST API")
    sub.add_parser("check-config", help="validate the config file and all component options")
    sub.add_parser("plugins", help="list available components in every registry")

    test = sub.add_parser("test-notify", help="send a test alert through the notifiers")
    test.add_argument(
        "--severity",
        type=Severity.parse,
        default=Severity.CRITICAL,
        help="info, warning or critical (default: critical, so every route fires)",
    )
    test.add_argument(
        "--notifier",
        action="append",
        dest="notifiers",
        metavar="NAME",
        help="only this notifier (repeatable; default: all enabled)",
    )
    test.add_argument("--no-snapshot", action="store_true", help="send without an image")

    replay = sub.add_parser(
        "replay",
        help="run a camera's pipeline on recorded clips; nothing is delivered unless --notify",
    )
    replay.add_argument("clips", nargs="+", type=Path, metavar="CLIP", help="video files")
    replay.add_argument("--camera", help="camera whose detectors and plugins to use")
    replay.add_argument(
        "--expect", type=Path, metavar="LABELS", help="score events against a labels file"
    )
    replay.add_argument("--json", action="store_true", help="print one JSON document")
    replay.add_argument("--notify", action="store_true", help="deliver events to the notifiers")

    new = sub.add_parser("new", help="scaffold a component: module, contract test and docs page")
    new.add_argument("kind", choices=kinds(), help="component kind")
    new.add_argument("name", help="registered name, e.g. night_wander")
    new.add_argument(
        "--package",
        type=Path,
        metavar="DIR",
        help="create it in the external package at DIR instead of this repo",
    )
    new.add_argument(
        "--root", type=Path, default=Path(), help="repository root (default: current directory)"
    )
    return parser


def _load(args: argparse.Namespace) -> Config:
    config = load_config(args.config, os.environ)
    setup_logging(config.logging.level, config.secrets)
    return config


def cmd_check_config(args: argparse.Namespace, out: TextIO) -> int:
    """Validate config and construct every enabled component (nothing is started)."""
    config = _load(args)
    runtime = Runtime(config)
    runtime.stop()
    names = ", ".join(r.name for r in runtime.dispatcher.routes) or "none"
    cameras = ", ".join(runtime.workers) or "none"
    print(f"config OK: {args.config} (notifiers: {names}; cameras: {cameras})", file=out)
    for name in weak_secrets(config.secrets, os.environ):
        print(
            f"warning: {name} is shorter than {WEAK_SECRET_LENGTH} characters; "
            "use a longer random value",
            file=out,
        )
    return 0


def weak_secrets(used: Collection[str], env: Mapping[str, str]) -> list[str]:
    """Names of secret-looking variables the config uses whose values are short."""
    return sorted(
        name
        for name, value in env.items()
        if SECRET_NAME.search(name) and value in used and len(value) < WEAK_SECRET_LENGTH
    )


def _wait_for_signal() -> None:
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    stop.wait()


def cmd_run(args: argparse.Namespace, out: TextIO) -> int:
    """Run until SIGINT/SIGTERM."""
    config = _load(args)
    runtime = Runtime(config)
    runtime.start()
    try:
        if config.api.enabled:
            app = create_app(runtime, test_snapshot=load_test_snapshot())
            print(f"API on http://{config.api.host}:{config.api.port} (docs: /docs)", file=out)
            uvicorn.run(  # handles SIGINT/SIGTERM itself
                app,
                host=config.api.host,
                port=config.api.port,
                log_config=None,  # keep our redacting log handler
                access_log=False,  # no per-request noise (health checks)
            )
        else:
            _wait_for_signal()
    finally:
        runtime.stop()
    return 0


def cmd_plugins(_args: argparse.Namespace, out: TextIO) -> int:
    """Print the names available in each registry."""
    for kind, registry in Registry.all().items():
        print(f"{kind}s:", file=out)
        for name in registry.names():
            print(f"  {name}", file=out)
    return 0


def cmd_test_notify(args: argparse.Namespace, out: TextIO) -> int:
    """Send a clearly-labelled test event; exit 1 unless every route delivered."""
    config = _load(args)
    dispatcher = build_dispatcher(config, only=args.notifiers)
    if not dispatcher.routes:
        print("no notifiers configured", file=out)
        return 1
    event = Event(
        camera="test",
        plugin="test_notify",
        type="test.notification",
        severity=args.severity,
        title="ipcam test alert",
        message="This is a test. If you received it, alerts reach this channel.",
        snapshot=None if args.no_snapshot else load_test_snapshot(),
    )
    try:
        result = dispatcher.dispatch(event, force=True)
    finally:
        dispatcher.close()
    for name in result.delivered:
        print(f"  ok      {name}", file=out)
    for name in result.skipped:
        print(f"  skipped {name} (min_severity above {event.severity})", file=out)
    for name, error in result.failed.items():
        print(f"  FAILED  {name}: {error}", file=out)
    return 1 if result.failed or not result.delivered else 0


def _replay_camera(config: Config, camera: str | None) -> str:
    if camera is not None:
        return camera
    if len(config.cameras) == 1:
        return next(iter(config.cameras))
    msg = "choose a camera with --camera (the config has several or none)"
    raise ConfigError(msg)


def cmd_replay(args: argparse.Namespace, out: TextIO) -> int:
    """Replay clips; print events, scores (with --expect) and detector timings."""
    config = _load(args)
    camera = _replay_camera(config, args.camera)
    labels = load_labels(args.expect) if args.expect else None
    if labels is not None:
        for clip in args.clips:
            labels.for_clip(clip)  # fail before running anything
    runs = []
    for clip in args.clips:
        try:
            run = replay_clip(config, camera, clip, notify=args.notify)
        except SourceError as exc:
            msg = f"{clip}: {exc}"
            raise ConfigError(msg) from None
        runs.append(run)
        if not args.json:
            for replayed in run.events:
                print(json.dumps(replayed.to_dict()), file=out)
    scores, total = score_runs(runs, labels) if labels is not None else (None, None)
    if args.json:
        print(report_json(runs, scores, total), file=out)
        return 0
    if scores is not None and total is not None:
        print(f"\n{score_table(scores, total)}", file=out)
    print(f"\n{timing_table(runs)}", file=out)
    return 0


def cmd_new(args: argparse.Namespace, out: TextIO) -> int:
    """Write a new component's files; exit 1 (writing nothing) if any already exists."""
    try:
        scaffold = plan(args.kind, args.name, root=args.root, package=args.package)
    except ScaffoldError as exc:
        print(f"error: {exc}", file=out)
        return 1
    write(scaffold)
    for path in scaffold.files:
        print(f"  created {path}", file=out)
    print("next:", file=out)
    for step in scaffold.next_steps:
        print(f"  - {step}", file=out)
    return 0


COMMANDS: dict[str, Callable[[argparse.Namespace, TextIO], int]] = {
    "run": cmd_run,
    "check-config": cmd_check_config,
    "plugins": cmd_plugins,
    "test-notify": cmd_test_notify,
    "new": cmd_new,
    "replay": cmd_replay,
}


def main(
    argv: Sequence[str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Run the CLI and return a process exit code (2 for configuration errors)."""
    args = build_parser().parse_args(argv)
    try:
        return COMMANDS[args.command](args, out or sys.stdout)
    except ConfigError as exc:
        print(f"error: {exc}", file=err or sys.stderr)
        return 2
