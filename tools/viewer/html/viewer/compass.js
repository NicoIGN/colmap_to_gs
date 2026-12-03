// Boussole : clic = vue de dessus avec le nord en haut ; glisser horizontal = rotation autour de l'axe principal.
// Les helpers prennent des {x, y, z} simples pour rester testables sans three.js.

const DRAG_THRESHOLD_PX = 4;

// Nord = +Y projeté sur le plan perpendiculaire à l'axe principal (repli sur +X si l'axe est parallèle à Y).
export function northAxis(axis) {
  const length = Math.hypot(axis.x, axis.y, axis.z) || 1;
  const a = { x: axis.x / length, y: axis.y / length, z: axis.z / length };
  for (const candidate of [{ x: 0, y: 1, z: 0 }, { x: 1, y: 0, z: 0 }]) {
    const d = candidate.x * a.x + candidate.y * a.y + candidate.z * a.z;
    const n = {
      x: candidate.x - d * a.x,
      y: candidate.y - d * a.y,
      z: candidate.z - d * a.z,
    };
    const norm = Math.hypot(n.x, n.y, n.z);
    if (norm > 1e-6) return { x: n.x / norm, y: n.y / norm, z: n.z / norm };
  }
  return null;
}

// Angle de l'aiguille en degrés (sens horaire positif) : 0 = nord vers le haut de l'écran.
// right / up : axes écran de la caméra exprimés en monde.
export function northScreenAngleDeg(north, right, up) {
  const dot = (a, b) => a.x * b.x + a.y * b.y + a.z * b.z;
  return Math.atan2(dot(north, right), dot(north, up)) * 180 / Math.PI;
}

export function createCompass({ container, onReset, onYaw }) {
  const element = document.createElement("div");
  element.id = "compass";
  element.title = "Clic : vue de dessus, nord en haut · glisser : rotation autour de l'axe principal";
  element.setAttribute("role", "button");
  element.setAttribute("aria-label", "Boussole : vue de dessus, nord en haut");
  element.innerHTML = `
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <circle cx="32" cy="32" r="30" fill="#10131bcc" stroke="#ffffff55" stroke-width="1.5"/>
      <g class="needle">
        <polygon points="32,6 38,32 32,28 26,32" fill="#e5484d"/>
        <polygon points="32,58 38,32 32,36 26,32" fill="#ffffff"/>
      </g>
      <text x="32" y="13" text-anchor="middle" font-size="8" fill="#fff" font-family="sans-serif">N</text>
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

  let drag = null;

  element.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    drag = { id: event.pointerId, startX: event.clientX, x: event.clientX, moved: false };
    element.setPointerCapture(event.pointerId);
  });

  element.addEventListener("pointermove", (event) => {
    if (!drag || drag.id !== event.pointerId) return;
    if (!drag.moved && Math.abs(event.clientX - drag.startX) < DRAG_THRESHOLD_PX) return;
    const dx = event.clientX - drag.x;
    drag.moved = true;
    drag.x = event.clientX;
    if (dx) onYaw?.(dx);
  });

  const end = (event) => {
    if (!drag || drag.id !== event.pointerId) return;
    const wasClick = !drag.moved && event.type === "pointerup";
    drag = null;
    if (wasClick) onReset?.();
  };
  element.addEventListener("pointerup", end);
  element.addEventListener("pointercancel", end);

  return {
    update(angleDeg) {
      needle.setAttribute("transform", `rotate(${angleDeg} 32 32)`);
    },
    dispose() {
      element.remove();
    },
  };
}
