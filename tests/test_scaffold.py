"""``ipcam new``: every kind scaffolds lint-clean code that passes its own contract."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from ipcam import scaffold
from ipcam.cli import main
from ipcam.registry import Registry
from ipcam.scaffold import ScaffoldError, kinds, plan, write

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
KINDS = ["detector", "gateway", "notifier", "plugin", "source"]


def test_every_ipcam_registry_has_a_template():
    ours = [k for k, r in Registry.all().items() if (r.package or "").startswith("ipcam.")]
    assert sorted(ours) == KINDS
    assert set(KINDS) <= set(kinds())
    for kind in KINDS:
        plan(kind, "probe", root=Path("/nonexistent"))  # renders without error


# ---------------------------------------------------------------- in this repo


def test_in_repo_layout(tmp_path):
    scaffold = plan("plugin", "night_wander", root=tmp_path)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in scaffold.files) == [
        "docs/architecture/plugins/night-wander.md",
        "src/ipcam/plugins/night_wander.py",
        "tests/test_plugin_night_wander.py",
    ]
    module = scaffold.files[tmp_path / "src/ipcam/plugins/night_wander.py"]
    assert '@plugins.register("night_wander")' in module
    assert "class NightWander(Plugin):" in module
    test = scaffold.files[tmp_path / "tests/test_plugin_night_wander.py"]
    assert "from ipcam.plugins.night_wander import NightWander\nfrom ipcam.sdk import Frame" in test
    assert any("zensical.toml" in step for step in scaffold.next_steps)


@pytest.mark.parametrize(
    ("kind", "name", "message"),
    [
        ("widget", "x", "unknown kind 'widget'"),
        ("plugin", "Night-Wander", "invalid name"),
        ("plugin", "1st", "invalid name"),
    ],
)
def test_rejects_bad_input(kind, name, message, tmp_path):
    with pytest.raises(ScaffoldError, match=message):
        plan(kind, name, root=tmp_path)


def test_never_overwrites(tmp_path):
    write(plan("detector", "glow", root=tmp_path))
    with pytest.raises(ScaffoldError, match="refusing to overwrite"):
        plan("detector", "glow", root=tmp_path)


def test_missing_template_is_reported(monkeypatch):
    monkeypatch.setattr(scaffold, "TEMPLATE_META", "missing.toml")
    with pytest.raises(ScaffoldError, match="no template for kind 'plugin'"):
        plan("plugin", "x", root=Path())


# ---------------------------------------------------------------- external package


def test_new_package_gets_a_pyproject_with_the_entry_point(tmp_path):
    package = tmp_path / "ipcam-night-wander"
    scaffold = plan("plugin", "night_wander", root=tmp_path, package=package)
    write(scaffold)
    pyproject = tomllib.loads((package / "pyproject.toml").read_text())
    assert pyproject["project"]["name"] == "ipcam-night-wander"
    assert pyproject["project"]["entry-points"]["ipcam.plugins"] == {
        "night_wander": "ipcam_night_wander.night_wander:NightWander"
    }
    assert (package / "src/ipcam_night_wander/__init__.py").exists()
    assert (package / "tests/test_night_wander.py").exists()
    assert (package / "docs/night-wander.md").exists()
    assert not any("entry point" in step for step in scaffold.next_steps)


def test_existing_package_gets_the_entry_point_as_a_hint(tmp_path):
    package = tmp_path / "pkg"
    write(plan("plugin", "first", root=tmp_path, package=package))
    second = plan("detector", "second", root=tmp_path, package=package)
    assert package / "pyproject.toml" not in second.files
    assert package / "src/pkg/__init__.py" not in second.files
    hint = second.next_steps[0]
    assert '[project.entry-points."ipcam.detectors"]' in hint
    assert 'second = "pkg.second:SecondDetector"' in hint


# ---------------------------------------------------------------- generated code works


def run(*cmd: str, cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 - fixed tool invocations on generated files
        [sys.executable, "-m", *cmd],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("kind", KINDS)
def test_generated_in_repo_code_is_lint_clean(kind, tmp_path):
    scaffold = plan(kind, f"scaffolded_{kind}", root=tmp_path)
    write(scaffold)
    paths = [str(p) for p in scaffold.files if p.suffix == ".py"]
    config = str(ROOT / "pyproject.toml")
    # In the real repo ruff finds the module under src/ipcam; in tmp_path it needs telling.
    first_party = 'lint.isort.known-first-party = ["ipcam"]'
    test_rules = PYPROJECT["tool"]["ruff"]["lint"]["per-file-ignores"]["tests/**"]
    tests_ignore = f"lint.extend-per-file-ignores = {{'{tmp_path}/tests/**' = {test_rules!r}}}"
    lint = run(
        "ruff", "check", "--config", config, "--config", first_party,
        "--config", tests_ignore, "--extend-ignore", "INP001", *paths, cwd=ROOT,
    )  # fmt: skip
    assert lint.returncode == 0, lint.stdout + lint.stderr
    fmt = run("ruff", "format", "--check", "--config", config, *paths, cwd=ROOT)
    assert fmt.returncode == 0, fmt.stdout + fmt.stderr
    module = next(p for p in paths if "/src/" in p)
    magic = run("flake8", "--config", str(ROOT / ".flake8"), module, cwd=ROOT)
    assert magic.returncode == 0, magic.stdout


@pytest.mark.parametrize("kind", KINDS)
def test_generated_package_passes_its_contract(kind, tmp_path):
    package = tmp_path / f"ipcam-scaffolded-{kind}"
    write(plan(kind, f"scaffolded_{kind}", root=tmp_path, package=package))
    env = {**os.environ, "PYTHONPATH": str(package / "src")}
    result = run("pytest", "-q", "-p", "no:cacheprovider", cwd=package, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "passed" in result.stdout


# ---------------------------------------------------------------- CLI


def test_cli_new(tmp_path, capsys):
    assert main(["new", "gateway", "relay", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "created" in out
    assert "src/ipcam/gateways/relay.py" in out
    assert "next:" in out
    assert main(["new", "gateway", "relay", "--root", str(tmp_path)]) == 1
    assert "refusing to overwrite" in capsys.readouterr().out
