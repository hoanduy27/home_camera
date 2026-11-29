"""Browser tests for the docs' Mermaid viewer (docs/assets/javascripts/mermaid-viewer.js).

Run with ``uv run task docs:e2e``. They need a built site (the fixture builds it)
and a Chromium: ``uv run playwright install chromium``, or set
``E2E_BROWSER_CHANNEL=chrome`` to use an installed Google Chrome.
"""

import functools
import http.server
import os
import re
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[2]
SITE = ROOT / "site"
DIAGRAM = ".mv-stage > div.mermaid"


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    subprocess.run(
        [sys.executable, "-m", "zensical", "build", "--clean"],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        b = p.chromium.launch(channel=os.environ.get("E2E_BROWSER_CHANNEL") or None)
        yield b
        b.close()


@pytest.fixture
def page(browser, base_url):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{base_url}/architecture/")
    page.wait_for_selector(f".mv {DIAGRAM}", timeout=15_000)
    page.locator(".mv").scroll_into_view_if_needed()
    yield page
    assert not errors, errors
    page.close()


def transform(page) -> str:
    return page.eval_on_selector(DIAGRAM, "e => e.style.transform")


def scale(page) -> float:
    m = re.search(r"scale\(([\d.]+)\)", transform(page))
    return float(m.group(1)) if m else 1.0


def stage_centre(page) -> tuple[float, float]:
    box = page.locator(".mv-stage").bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def is_fullscreen(page) -> bool:
    return page.evaluate(
        "Boolean(document.fullscreenElement || document.querySelector('.mv.mv-fullscreen'))"
    )


def test_diagram_wrapped_full_width_with_toolbar(page):
    assert page.locator(".mv").count() == 1
    assert page.locator(".mv .mv-btn").count() == 4
    width = page.eval_on_selector(DIAGRAM, "e => e.offsetWidth")
    content = page.eval_on_selector(".md-content__inner", "e => e.clientWidth")
    assert width > 0.8 * content


def test_zoom_buttons(page):
    page.locator(".mv").hover()
    page.click(".mv-zoomIn")
    assert scale(page) == pytest.approx(1.25)
    page.click(".mv-zoomOut")
    assert scale(page) == pytest.approx(1.0)


def test_drag_pans_and_double_click_resets(page):
    cx, cy = stage_centre(page)
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + 120, cy + 40, steps=5)
    page.mouse.up()
    assert "translate(120px, 40px)" in transform(page)
    page.mouse.dblclick(cx, cy)
    assert transform(page) == "translate(0px, 0px) scale(1)"


def test_plain_wheel_scrolls_page_but_ctrl_wheel_zooms(page):
    cx, cy = stage_centre(page)
    before = page.evaluate("scrollY")
    page.mouse.move(cx, cy)
    page.mouse.wheel(0, 200)
    page.wait_for_timeout(300)
    assert scale(page) == 1.0
    assert page.evaluate("scrollY") > before

    cx, cy = stage_centre(page)
    page.mouse.move(cx, cy)
    page.keyboard.down("Control")
    page.mouse.wheel(0, -300)
    page.keyboard.up("Control")
    page.wait_for_timeout(200)
    assert scale(page) > 1.2


def test_keyboard(page):
    page.focus(".mv-stage")
    page.keyboard.press("+")
    assert scale(page) == pytest.approx(1.25)
    page.keyboard.press("ArrowLeft")
    assert "translate(" in transform(page)
    page.keyboard.press("0")
    assert scale(page) == 1.0


def test_fullscreen_fits_centres_and_exits(page):
    page.locator(".mv").hover()
    page.click(".mv-enter")
    page.wait_for_timeout(500)
    assert is_fullscreen(page)
    assert scale(page) != 1.0
    top, bottom, height = page.eval_on_selector(
        DIAGRAM,
        "e => { const r = e.getBoundingClientRect(); return [r.top, r.bottom, innerHeight] }",
    )
    assert abs(top - (height - bottom)) < 4  # vertically centred

    page.mouse.move(640, 450)
    fitted = scale(page)
    page.mouse.wheel(0, -200)  # plain wheel zooms while fullscreen
    page.wait_for_timeout(200)
    assert scale(page) > fitted

    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    assert not is_fullscreen(page)
    assert scale(page) == 1.0


def test_instant_navigation_enhances_new_page(page):
    # An in-page link (the sidebar entry sits in a collapsed section) also navigates instantly.
    page.locator('.md-content a[href$="fall-detection/"]').first.click()
    page.wait_for_url("**/fall-detection/")
    page.wait_for_selector(f".mv {DIAGRAM}", timeout=15_000)
    assert page.locator(".mv").count() == 1


def test_touch_layout(browser, base_url):
    page = browser.new_page(viewport={"width": 390, "height": 844}, has_touch=True)
    page.goto(f"{base_url}/architecture/")
    page.wait_for_selector(f".mv {DIAGRAM}", timeout=15_000)
    toolbar = page.eval_on_selector(
        ".mv-toolbar", "e => [getComputedStyle(e).position, getComputedStyle(e).opacity]"
    )
    assert toolbar == ["static", "1"]  # above the diagram, always visible
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
    page.close()
