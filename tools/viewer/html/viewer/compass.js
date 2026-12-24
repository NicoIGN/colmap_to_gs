const DRAG_THRESHOLD_PX = 4;

export function northAxis(axis) {
  const length = Math.hypot(axis.x, axis.y, axis.z) || 1;

  const a = {
    x: axis.x / length,
    y: axis.y / length,
    z: axis.z / length,
  };

  for (const candidate of [
    { x: 0, y: 1, z: 0 },
    { x: 1, y: 0, z: 0 },
  ]) {
    const d =
      candidate.x * a.x +
      candidate.y * a.y +
      candidate.z * a.z;

    const n = {
      x: candidate.x - d * a.x,
      y: candidate.y - d * a.y,
      z: candidate.z - d * a.z,
    };

    const norm = Math.hypot(n.x, n.y, n.z);

    if (norm > 1e-6) {
      return {
        x: n.x / norm,
        y: n.y / norm,
        z: n.z / norm,
      };
    }
  }

  return null;
}

export function northScreenAngleDeg(north, right, up) {
  const dot = (a, b) =>
    a.x * b.x + a.y * b.y + a.z * b.z;

  return Math.atan2(dot(north, right), dot(north, up)) *
    180 / Math.PI;
}

export function createCompass({ container, onReset, onYaw, onAlign }) {
  const element = document.createElement("div");

  element.id = "compass";
  element.title =
    "Clic : vue de dessus, nord en haut · glisser : rotation autour de l'axe principal";

  element.setAttribute("role", "button");
  element.setAttribute("aria-label", "Boussole : vue de dessus, nord en haut");

  element.innerHTML = `
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <circle cx="32" cy="32" r="30"
        fill="#10131bcc" stroke="#ffffff55" stroke-width="1.5"/>
      <g class="needle">
        <polygon points="32,6 38,32 32,28 26,32" fill="#e5484d"/>
        <polygon points="32,58 38,32 32,36 26,32" fill="#ffffff"/>
      </g>
      <text x="32" y="13" text-anchor="middle"
        font-size="8" fill="#fff" font-family="sans-serif">N</text>
    </svg>`;

  Object.assign(element.style, {
    position: "absolute",
    top: "16px",
    right: "16px",
    left: "auto",
    zIndex: "6",
    width: "56px",
    height: "56px",
    cursor: "pointer",
    touchAction: "none",
    userSelect: "none",
  });

  const needle = element.querySelector(".needle");

  container.appendChild(element);

  const axes = document.createElement("div");

  axes.id = "orientationAxes";
  axes.setAttribute("role", "button");
  axes.setAttribute("aria-label", "Repère des axes X, Y et Z");
  axes.title =
    "Clic : aligner la vue sur le repère · glisser : rotation autour de l'axe principal";

  Object.assign(axes.style, {
    position: "absolute",
    top: "16px",
    right: "80px",
    width: "56px",
    height: "56px",
    zIndex: "6",
    pointerEvents: "auto",
    cursor: "pointer",
    touchAction: "none",
    userSelect: "none",
  });

  axes.innerHTML = `
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <circle cx="32" cy="32" r="30"
        fill="#10131bcc" stroke="#ffffff55" stroke-width="1.5"/>
      <g class="axis-lines" stroke-width="2.8"
         stroke-linecap="round" fill="none">
        <line class="axis-x" x1="32" y1="32" x2="50" y2="32"
          stroke="#ff5555"/>
        <line class="axis-y" x1="32" y1="32" x2="32" y2="14"
          stroke="#55dd88"/>
        <line class="axis-z" x1="32" y1="32" x2="45" y2="45"
          stroke="#5599ff"/>
      </g>
      <g font-family="sans-serif" font-size="9"
         font-weight="bold" text-anchor="middle">
        <text class="label-x" fill="#ff7777">X</text>
        <text class="label-y" fill="#77eeaa">Y</text>
        <text class="label-z" fill="#77aaff">Z</text>
      </g>
      <circle cx="32" cy="32" r="2.5" fill="#ffffff"/>
    </svg>`;

  container.appendChild(axes);

  const axisElements = [
    {
      vector: { x: 1, y: 0, z: 0 },
      line: axes.querySelector(".axis-x"),
      label: axes.querySelector(".label-x"),
    },
    {
      vector: { x: 0, y: 1, z: 0 },
      line: axes.querySelector(".axis-y"),
      label: axes.querySelector(".label-y"),
    },
    {
      vector: { x: 0, y: 0, z: 1 },
      line: axes.querySelector(".axis-z"),
      label: axes.querySelector(".label-z"),
    },
  ];

  function setVerticalAxis(axis, right) {
    const z = {
      x: axis.x,
      y: axis.y,
      z: axis.z,
    };

    const length = Math.hypot(z.x, z.y, z.z);

    if (length < 1e-8) return;

    z.x /= length;
    z.y /= length;
    z.z /= length;

    // X = projection de la droite caméra dans le plan perpendiculaire à Z.
    const dot =
      z.x * right.x +
      z.y * right.y +
      z.z * right.z;

    const x = {
      x: right.x - dot * z.x,
      y: right.y - dot * z.y,
      z: right.z - dot * z.z,
    };

    const xLength = Math.hypot(x.x, x.y, x.z);

    if (xLength < 1e-8) return;

    x.x /= xLength;
    x.y /= xLength;
    x.z /= xLength;

    // Y = Z × X : repère orthonormé direct.
    const y = {
      x: z.y * x.z - z.z * x.y,
      y: z.z * x.x - z.x * x.z,
      z: z.x * x.y - z.y * x.x,
    };

    axisElements[0].vector = x;
    axisElements[1].vector = y;
    axisElements[2].vector = z;
  }

  function updateAxes(right, up) {
    if (!right || !up) return;

    const dot = (a, b) =>
      a.x * b.x + a.y * b.y + a.z * b.z;

    for (const axis of axisElements) {
      const x = dot(axis.vector, right);
      const y = dot(axis.vector, up);
      const length = Math.hypot(x, y);

      if (length < 1e-5) {
        axis.line.style.display = "none";
        axis.label.style.display = "none";
        continue;
      }

      axis.line.style.display = "";
      axis.label.style.display = "";

      const scale = 19 / Math.max(1, length);
      const ex = 32 + x * scale;
      const ey = 32 - y * scale;

      axis.line.setAttribute("x1", "32");
      axis.line.setAttribute("y1", "32");
      axis.line.setAttribute("x2", ex);
      axis.line.setAttribute("y2", ey);

      axis.label.setAttribute("x", ex + x / length * 6);
      axis.label.setAttribute("y", ey - y / length * 6 + 3);
    }
  }

  function createDragState(event) {
    return {
      id: event.pointerId,
      startX: event.clientX,
      x: event.clientX,
      moved: false,
    };
  }

  let compassDrag = null;
  let axesDrag = null;

  // Interaction de la boussole.
  element.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;

    event.preventDefault();

    compassDrag = createDragState(event);

    element.setPointerCapture(event.pointerId);
  });

  element.addEventListener("pointermove", (event) => {
    if (!compassDrag || compassDrag.id !== event.pointerId) return;

    if (
      !compassDrag.moved &&
      Math.abs(event.clientX - compassDrag.startX) < DRAG_THRESHOLD_PX
    ) {
      return;
    }

    const dx = event.clientX - compassDrag.x;

    compassDrag.moved = true;
    compassDrag.x = event.clientX;

    if (dx) onYaw?.(dx);
  });

  const endCompassDrag = (event) => {
    if (!compassDrag || compassDrag.id !== event.pointerId) return;

    const wasClick =
      !compassDrag.moved && event.type === "pointerup";

    compassDrag = null;

    if (wasClick) onReset?.();
  };

  element.addEventListener("pointerup", endCompassDrag);
  element.addEventListener("pointercancel", endCompassDrag);

  // Interaction du trièdre.
  axes.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;

    event.preventDefault();
    event.stopPropagation();

    axesDrag = createDragState(event);

    axes.setPointerCapture(event.pointerId);
  });

  axes.addEventListener("pointermove", (event) => {
    if (!axesDrag || axesDrag.id !== event.pointerId) return;

    if (
      !axesDrag.moved &&
      Math.abs(event.clientX - axesDrag.startX) < DRAG_THRESHOLD_PX
    ) {
      return;
    }

    const dx = event.clientX - axesDrag.x;

    axesDrag.moved = true;
    axesDrag.x = event.clientX;

    if (dx) onYaw?.(dx);
  });

  const endAxesDrag = (event) => {
    if (!axesDrag || axesDrag.id !== event.pointerId) return;

    const wasClick =
      !axesDrag.moved && event.type === "pointerup";

    axesDrag = null;

    if (wasClick) onAlign?.();
  };

  axes.addEventListener("pointerup", endAxesDrag);
  axes.addEventListener("pointercancel", endAxesDrag);

  return {
    setVerticalAxis,

    update(angleDeg, right, up) {
      needle.setAttribute(
        "transform",
        `rotate(${angleDeg} 32 32)`
      );

      updateAxes(right, up);
    },

    dispose() {
      element.remove();
      axes.remove();
    },
  };
}
