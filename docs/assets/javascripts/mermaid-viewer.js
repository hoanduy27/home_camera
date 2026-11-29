/*
 * Pan, zoom and fullscreen for Mermaid diagrams.
 *
 * Zensical renders each diagram into a *closed* shadow root on <div class="mermaid">,
 * so the SVG itself is unreachable. Instead, every diagram host is wrapped in a viewer
 * and moved/scaled as a whole with a CSS transform.
 *
 *   drag            pan
 *   Ctrl/⌘ + wheel  zoom at cursor (plain wheel zooms only in fullscreen)
 *   pinch           zoom (touch, trackpad)
 *   double-click    reset
 *   + / - / 0       zoom in / out / reset   (when the diagram has focus)
 *   arrows          pan
 *   f               toggle fullscreen; Esc leaves it
 */
(() => {
  "use strict";

  const MIN_SCALE = 0.2;
  const MAX_SCALE = 10;
  const STEP = 1.25;
  const PAN_STEP = 40;
  const MARK = "data-mermaid-viewer";

  const ICONS = {
    zoomIn: '<path d="M11 8v6M8 11h6"/><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    zoomOut: '<path d="M8 11h6"/><circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    reset: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>',
    enter: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
    exit: '<path d="M8 3v3a2 2 0 0 1-2 2H3M21 8h-3a2 2 0 0 1-2-2V3M3 16h3a2 2 0 0 1 2 2v3M16 21v-3a2 2 0 0 1 2-2h3"/>',
  };

  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
  const nativeFullscreen = () => Boolean(document.fullscreenEnabled);

  function button(name, label, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `mv-btn mv-${name}`;
    b.title = label;
    b.setAttribute("aria-label", label);
    b.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      onClick();
    });
    return b;
  }

  function enhance(host) {
    if (host.hasAttribute(MARK) || !host.isConnected) return;
    host.setAttribute(MARK, "");

    // A plain div: the theme styles <figure> as shrink-to-fit, which collapses the diagram.
    const viewer = document.createElement("div");
    viewer.className = "mv";
    const stage = document.createElement("div");
    stage.className = "mv-stage";
    stage.tabIndex = 0;
    stage.setAttribute("role", "img");
    stage.setAttribute(
      "aria-label",
      "Diagram. Drag to pan, Ctrl plus scroll or plus and minus keys to zoom, 0 to reset, F for fullscreen.",
    );
    const bar = document.createElement("div");
    bar.className = "mv-toolbar";

    host.replaceWith(viewer);
    stage.append(host);
    viewer.append(bar, stage);

    let scale = 1;
    let x = 0;
    let y = 0;

    const apply = () => {
      host.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
      viewer.classList.toggle("mv-transformed", scale !== 1 || x !== 0 || y !== 0);
    };

    // Point (px, py) is in the host's untransformed layout coordinates; it stays put.
    const zoomAt = (factor, px, py) => {
      const next = clamp(scale * factor, MIN_SCALE, MAX_SCALE);
      const k = next / scale;
      x = px - (px - x) * k;
      y = py - (py - y) * k;
      scale = next;
      apply();
    };

    // Client coordinates → host layout coordinates (offsetLeft ignores transforms).
    const local = (clientX, clientY) => {
      const r = stage.getBoundingClientRect();
      return [clientX - r.left - host.offsetLeft, clientY - r.top - host.offsetTop];
    };

    const zoomCentre = (factor) => {
      const [px, py] = local(
        stage.getBoundingClientRect().left + stage.clientWidth / 2,
        stage.getBoundingClientRect().top + stage.clientHeight / 2,
      );
      zoomAt(factor, px, py);
    };

    const reset = () => {
      scale = 1;
      x = 0;
      y = 0;
      apply();
    };

    // Fit the diagram into the stage and centre it (used in fullscreen).
    const fit = () => {
      const w = host.offsetWidth;
      const h = host.offsetHeight;
      if (!w || !h) return reset();
      scale = clamp(Math.min(stage.clientWidth / w, stage.clientHeight / h) * 0.95, MIN_SCALE, MAX_SCALE);
      x = (stage.clientWidth - w * scale) / 2 - host.offsetLeft;
      y = (stage.clientHeight - h * scale) / 2 - host.offsetTop;
      apply();
    };

    // ------------------------------------------------------------- fullscreen
    const isFullscreen = () =>
      document.fullscreenElement === viewer || viewer.classList.contains("mv-fullscreen");

    const fsButton = button("enter", "Fullscreen", () => toggleFullscreen());
    const syncFullscreen = () => {
      const on = isFullscreen();
      fsButton.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${on ? ICONS.exit : ICONS.enter}</svg>`;
      fsButton.title = on ? "Exit fullscreen" : "Fullscreen";
      fsButton.setAttribute("aria-label", fsButton.title);
      document.documentElement.classList.toggle("mv-noscroll", viewer.classList.contains("mv-fullscreen"));
      requestAnimationFrame(on ? fit : reset);
      stage.focus({ preventScroll: true });
    };

    const toggleFullscreen = () => {
      if (nativeFullscreen()) {
        if (document.fullscreenElement === viewer) document.exitFullscreen();
        else viewer.requestFullscreen().catch(() => {});
      } else {
        viewer.classList.toggle("mv-fullscreen"); // CSS overlay fallback (e.g. iPhone Safari)
        syncFullscreen();
      }
    };
    viewer.addEventListener("fullscreenchange", syncFullscreen);

    bar.append(
      button("zoomIn", "Zoom in", () => zoomCentre(STEP)),
      button("zoomOut", "Zoom out", () => zoomCentre(1 / STEP)),
      button("reset", "Reset view", () => (isFullscreen() ? fit() : reset())),
      fsButton,
    );

    // ------------------------------------------------------------- wheel zoom
    stage.addEventListener(
      "wheel",
      (e) => {
        // Plain scrolling keeps scrolling the page unless the diagram is fullscreen.
        if (!(e.ctrlKey || e.metaKey || isFullscreen())) return;
        e.preventDefault();
        const [px, py] = local(e.clientX, e.clientY);
        zoomAt(Math.exp(-e.deltaY * 0.0015), px, py);
      },
      { passive: false },
    );

    // ------------------------------------------------------------- drag + pinch
    const pointers = new Map();
    let pinch = null;

    const pinchState = () => {
      const [a, b] = [...pointers.values()];
      return {
        dist: Math.hypot(a.x - b.x, a.y - b.y),
        midX: (a.x + b.x) / 2,
        midY: (a.y + b.y) / 2,
      };
    };

    stage.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" && e.button !== 0) return;
      stage.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) pinch = pinchState();
      stage.classList.add("mv-dragging");
    });

    stage.addEventListener("pointermove", (e) => {
      const prev = pointers.get(e.pointerId);
      if (!prev) return;
      if (pointers.size === 1) {
        x += e.clientX - prev.x;
        y += e.clientY - prev.y;
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        apply();
      } else if (pointers.size === 2 && pinch) {
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        const now = pinchState();
        x += now.midX - pinch.midX;
        y += now.midY - pinch.midY;
        const [px, py] = local(now.midX, now.midY);
        zoomAt(now.dist / pinch.dist, px, py);
        pinch = now;
      }
    });

    const release = (e) => {
      pointers.delete(e.pointerId);
      pinch = pointers.size === 2 ? pinchState() : null;
      if (pointers.size === 0) stage.classList.remove("mv-dragging");
    };
    stage.addEventListener("pointerup", release);
    stage.addEventListener("pointercancel", release);

    stage.addEventListener("dblclick", () => (isFullscreen() ? fit() : reset()));

    // ------------------------------------------------------------- keyboard
    stage.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const actions = {
        "+": () => zoomCentre(STEP),
        "=": () => zoomCentre(STEP),
        "-": () => zoomCentre(1 / STEP),
        0: () => (isFullscreen() ? fit() : reset()),
        f: toggleFullscreen,
        ArrowLeft: () => ((x += PAN_STEP), apply()),
        ArrowRight: () => ((x -= PAN_STEP), apply()),
        ArrowUp: () => ((y += PAN_STEP), apply()),
        ArrowDown: () => ((y -= PAN_STEP), apply()),
        Escape: () => isFullscreen() && toggleFullscreen(),
      };
      const action = actions[e.key];
      if (action) {
        e.preventDefault();
        action();
      }
    });
  }

  // Diagrams render asynchronously and pages swap in via instant navigation,
  // so watch the DOM rather than hooking a single page-load event.
  const scan = (root) => {
    if (root.matches?.("div.mermaid")) enhance(root);
    root.querySelectorAll?.(`div.mermaid:not([${MARK}])`).forEach(enhance);
  };
  new MutationObserver((mutations) => {
    for (const m of mutations) for (const node of m.addedNodes) if (node.nodeType === 1) scan(node);
  }).observe(document.body, { childList: true, subtree: true });
  scan(document);
})();
