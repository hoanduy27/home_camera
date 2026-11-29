import importlib
import sys
from importlib.metadata import EntryPoint

import pytest

import ipcam.registry
from ipcam.registry import Registry, RegistryError


class Widget:
    def __init__(self, *, size: int, colour: str = "red") -> None:
        self.size = size
        self.colour = colour


@pytest.fixture
def registry() -> Registry[Widget]:
    reg: Registry[Widget] = Registry("widget")
    reg.register("basic")(Widget)
    return reg


def fake_entry_points(monkeypatch, *eps: EntryPoint) -> None:
    def entry_points(*, group: str) -> list[EntryPoint]:
        return [ep for ep in eps if ep.group == group]

    monkeypatch.setattr(ipcam.registry, "entry_points", entry_points)


def test_register_returns_factory_unchanged():
    reg: Registry[Widget] = Registry("widget")
    assert reg.register("w")(Widget) is Widget


def test_create_passes_options(registry):
    widget = registry.create("basic", size=3, colour="blue")
    assert (widget.size, widget.colour) == (3, "blue")


def test_create_rejects_unknown_option_with_clear_message(registry):
    with pytest.raises(RegistryError, match=r"invalid options for widget 'basic'.*colur"):
        registry.create("basic", size=1, colur="blue")


def test_create_rejects_missing_required_option(registry):
    with pytest.raises(RegistryError, match="invalid options"):
        registry.create("basic")


def test_unknown_name_lists_available(registry):
    with pytest.raises(RegistryError, match=r"unknown widget 'nope' \(available: basic\)"):
        registry.get("nope")


def test_unknown_name_in_empty_registry():
    with pytest.raises(RegistryError, match=r"available: none"):
        Registry("widget").get("x")


def test_duplicate_registration_rejected(registry):
    class Other(Widget):
        pass

    with pytest.raises(RegistryError, match="already registered"):
        registry.register("basic")(Other)


def test_reregistering_same_factory_is_idempotent(registry):
    registry.register("basic")(Widget)
    assert registry.names() == ["basic"]


def test_contains(registry):
    assert "basic" in registry
    assert "other" not in registry


@pytest.fixture
def fake_package(tmp_path, monkeypatch):
    """A throwaway package whose modules self-register; no list of them anywhere."""
    pkg = tmp_path / "ipcam_fakepkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(
        "from ipcam.registry import Registry\n"
        "things = Registry('fake-thing', package='ipcam_fakepkg')\n"
    )
    (pkg / "alpha.py").write_text(
        "from ipcam_fakepkg import things\n@things.register('alpha')\nclass Alpha:\n    pass\n"
    )
    (pkg / "beta.py").write_text(
        "from ipcam_fakepkg import things\n"
        "@things.register('beta')\n"
        "def make_beta(*, size: int = 1):\n"
        "    return ('beta', size)\n"
    )
    (pkg / "_private.py").write_text("raise RuntimeError('private modules must not be imported')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "ipcam_fakepkg"
    for name in [m for m in sys.modules if m.startswith("ipcam_fakepkg")]:
        del sys.modules[name]


def test_package_modules_are_discovered_without_a_list(fake_package):
    things = importlib.import_module(fake_package).things
    assert things.names() == ["alpha", "beta"]
    assert things.create("beta", size=3) == ("beta", 3)


def test_registries_track_themselves(fake_package):
    things = importlib.import_module(fake_package).things
    assert Registry.all()["fake-thing"] is things
    assert list(Registry.all()) == sorted(Registry.all())


def test_entry_points_are_listed_and_loaded_lazily(monkeypatch):
    ep = EntryPoint(name="logger", value="ipcam.notifiers.log:LogNotifier", group="test.w")
    fake_entry_points(monkeypatch, ep)
    reg: Registry[object] = Registry("widget", group="test.w")
    assert reg.names() == ["logger"]
    assert type(reg.create("logger", logger="x")).__name__ == "LogNotifier"
    with pytest.raises(RegistryError, match="invalid options"):
        reg.create("logger", nope=1)


def test_create_skips_check_for_uninspectable_factories(monkeypatch):
    ep = EntryPoint(name="ordered", value="collections:OrderedDict", group="g")
    fake_entry_points(monkeypatch, ep)
    reg: Registry[object] = Registry("widget", group="g")
    assert reg.create("ordered", a=1) == {"a": 1}


def test_entry_point_cannot_shadow_builtin(monkeypatch, caplog):
    ep = EntryPoint(name="basic", value="collections:OrderedDict", group="test.widgets")
    fake_entry_points(monkeypatch, ep)
    reg: Registry[Widget] = Registry("widget", group="test.widgets")
    reg.register("basic")(Widget)
    assert reg.get("basic") is Widget
    assert "is built in" in caplog.text


def test_broken_entry_point_fails_only_when_requested(monkeypatch):
    good = EntryPoint(name="good", value="collections:OrderedDict", group="g")
    bad = EntryPoint(name="bad", value="ipcam_no_such_module_xyz:Thing", group="g")
    fake_entry_points(monkeypatch, good, bad)
    reg: Registry[object] = Registry("widget", group="g")
    assert reg.names() == ["bad", "good"]
    assert reg.get("good") is not None
    with pytest.raises(RegistryError, match=r"failed to load widget 'bad'"):
        reg.get("bad")


def test_loaded_entry_point_is_cached(monkeypatch):
    ep = EntryPoint(name="ordered", value="collections:OrderedDict", group="g")
    fake_entry_points(monkeypatch, ep)
    reg: Registry[object] = Registry("widget", group="g")
    assert reg.get("ordered") is reg.get("ordered")


def test_unregister_removes_factories_and_entry_points(monkeypatch):
    fake_entry_points(monkeypatch, EntryPoint("ext", "tests.nothing:Thing", "test.widgets"))
    reg: Registry[Widget] = Registry("widget", group="test.widgets")
    reg.register("basic")(Widget)
    reg.unregister("basic")
    reg.unregister("ext")
    assert reg.names() == []
    with pytest.raises(RegistryError, match="unknown widget 'basic'"):
        reg.unregister("basic")
