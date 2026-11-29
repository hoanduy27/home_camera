"""``ipcam new <kind> <name>``: scaffold a component, its contract test and a docs page.

Kinds are the registries' kinds; each needs a template directory under
``ipcam/templates/<kind>/`` (``template.toml``, ``module.py.tmpl``,
``test.py.tmpl``, ``page.md.tmpl``). Two targets:

- **this repo** (default): ``src/ipcam/<kind>s/<name>.py``, ``tests/test_<kind>_<name>.py``
  and a page in the kind's architecture docs folder;
- **an external package** (``package=<dir>``): ``<dir>/src/<pkg>/<name>.py``,
  ``<dir>/tests/test_<name>.py``, ``<dir>/docs/<name>.md`` and, if missing, a
  ``pyproject.toml`` declaring the entry point.

Existing files are never overwritten.
"""

import re
import tomllib
from dataclasses import dataclass
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from string import Template

from ipcam.registry import Registry

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
"""Component names: lowercase Python identifiers (they become module names)."""
TEMPLATE_PACKAGE = "templates"
"""Folder of :mod:`ipcam` holding one template directory per kind."""
TEMPLATE_META = "template.toml"
"""Per-kind settings: ``class_suffix``, ``contract``, ``docs_dir``."""
MODULE_TEMPLATE = "module.py.tmpl"
TEST_TEMPLATE = "test.py.tmpl"
PAGE_TEMPLATE = "page.md.tmpl"
PYPROJECT_TEMPLATE = "pyproject.toml.tmpl"
"""Shared template (in the templates folder itself) for new external packages."""
PYPROJECT = "pyproject.toml"


class ScaffoldError(ValueError):
    """The component can't be scaffolded (unknown kind, bad name, file exists)."""


@dataclass(frozen=True, slots=True)
class Scaffold:
    """What :func:`plan` will write, and what to tell the user afterwards."""

    files: dict[Path, str]
    next_steps: list[str]


def kinds() -> list[str]:
    """Kinds that can be scaffolded: every live registry (each must have a template)."""
    return list(Registry.all())


def _templates(kind: str) -> Traversable:
    folder = files("ipcam").joinpath(TEMPLATE_PACKAGE, kind)
    if not folder.joinpath(TEMPLATE_META).is_file():
        msg = f"no template for kind {kind!r}"
        raise ScaffoldError(msg)
    return folder


def _class_name(name: str, suffix: str) -> str:
    return "".join(part.capitalize() for part in name.split("_") if part) + suffix


def _import_key(line: str) -> str:
    """Sort ``from x import y`` lines by module, as isort does within a section."""
    return line.split()[1]


def plan(kind: str, name: str, *, root: Path, package: Path | None = None) -> Scaffold:
    """Render the files for a new *kind* component called *name*.

    Args:
        kind: A registry kind (``plugin``, ``detector``, ...).
        name: The registered name, e.g. ``night_wander``.
        root: Repository root (in-repo target).
        package: External package directory, or ``None`` for this repo.

    Raises:
        ScaffoldError: For an unknown kind, an invalid name or existing files.
    """
    registries = Registry.all()
    if kind not in registries:
        msg = f"unknown kind {kind!r} (choose from: {', '.join(registries)})"
        raise ScaffoldError(msg)
    if not NAME_PATTERN.match(name):
        msg = f"invalid name {name!r}: use lowercase letters, digits and underscores"
        raise ScaffoldError(msg)
    registry = registries[kind]
    folder = _templates(kind)
    meta = tomllib.loads(folder.joinpath(TEMPLATE_META).read_text(encoding="utf-8"))
    cls = _class_name(name, meta["class_suffix"])
    page = name.replace("_", "-") + ".md"

    if package is None:
        if registry.package is None:  # pragma: no cover - every built-in registry has one
            msg = f"the {kind} registry has no package to add a built-in to"
            raise ScaffoldError(msg)
        module = f"{registry.package}.{name}"
        paths = {
            MODULE_TEMPLATE: root / "src" / Path(*module.split(".")).with_suffix(".py"),
            TEST_TEMPLATE: root / "tests" / f"test_{kind}_{name}.py",
            PAGE_TEMPLATE: root / meta["docs_dir"] / page,
        }
        next_steps = [
            f"fill in {paths[MODULE_TEMPLATE].relative_to(root)} and its docs page",
            f"add {paths[PAGE_TEMPLATE].relative_to(root / 'docs')} to the nav in zensical.toml",
            "add a dated entry to docs/progress/changelog.md",
            "run `uv run task check`",
        ]
        extra: dict[Path, str] = {}
    else:
        pkg = package.resolve().name.replace("-", "_").lower()
        module = f"{pkg}.{name}"
        source = package / "src" / pkg
        paths = {
            MODULE_TEMPLATE: source / f"{name}.py",
            TEST_TEMPLATE: package / "tests" / f"test_{name}.py",
            PAGE_TEMPLATE: package / "docs" / page,
        }
        entry_point = f'[project.entry-points."{registry.group}"]\n{name} = "{module}:{cls}"'
        extra = {}
        if not (source / "__init__.py").exists():
            extra[source / "__init__.py"] = (
                f'"""{package.resolve().name}: components for ipcam."""\n'
            )
        if (package / PYPROJECT).exists():
            next_steps = [f"add the entry point to {package / PYPROJECT}:\n{entry_point}"]
        else:
            extra[package / PYPROJECT] = Template(
                files("ipcam").joinpath(TEMPLATE_PACKAGE, PYPROJECT_TEMPLATE).read_text("utf-8")
            ).substitute(dist=package.resolve().name, entry_point=entry_point)
            next_steps = []
        next_steps += [
            f"fill in {paths[MODULE_TEMPLATE]}",
            f"install it next to ipcam (`uv pip install -e {package}`) and run its tests",
        ]

    own = f"from {module} import {cls}"
    shared = list(meta["test_imports"])
    imports = (
        "\n".join(sorted([*shared, own], key=_import_key))
        if package is None
        else "\n".join(shared) + "\n\n" + own  # the package is first-party there
    )
    values = {
        "imports": imports,
        "key": name.upper(),
        "name": name,
        "kind": kind,
        "cls": cls,
        "module": module,
        "contract": meta["contract"],
        "title": name.replace("_", " ").capitalize(),
        "group": registry.group or "",
    }
    rendered = {
        path: Template(folder.joinpath(template).read_text(encoding="utf-8")).substitute(values)
        for template, path in paths.items()
    }
    out = {**extra, **rendered}
    existing = [str(p) for p in out if p.exists()]
    if existing:
        msg = f"refusing to overwrite: {', '.join(existing)}"
        raise ScaffoldError(msg)
    return Scaffold(files=out, next_steps=next_steps)


def write(scaffold: Scaffold) -> None:
    """Create the planned files (and their folders)."""
    for path, text in scaffold.files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
