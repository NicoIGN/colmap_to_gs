// Distance caméra → centre qui fait tenir tous les points dans le cadre, à orientation fixe.
// coordinates : [xs, ys, zs] en monde ; center, forward, right, up : { x, y, z } (forward, right, up unitaires).
// Le cadre vertical vaut tan(fov/2) / zoom en demi-hauteur par unité de profondeur ; la largeur suit l'aspect.
export function fitDistanceToPoints(coordinates, center, { forward, right, up }, {
  fovDeg, aspect, zoom = 1, minDistance = 1e-6, margin = 0.05,
}) {
  const ky = Math.tan((fovDeg * Math.PI) / 360) / zoom;
  const kx = ky * aspect;
  const [xs, ys, zs] = coordinates;
  let needed = -Infinity;
  for (let i = 0; i < xs.length; i++) {
    const dx = xs[i] - center.x;
    const dy = ys[i] - center.y;
    const dz = zs[i] - center.z;
    const depthOffset = dx * forward.x + dy * forward.y + dz * forward.z;
    const lateral = Math.abs(dx * right.x + dy * right.y + dz * right.z);
    const vertical = Math.abs(dx * up.x + dy * up.y + dz * up.z);
    // Point visible si |lateral| <= (depthOffset + D) * kx, et idem en vertical.
    needed = Math.max(needed, lateral / kx - depthOffset, vertical / ky - depthOffset);
  }
  if (!Number.isFinite(needed)) return null;
  return Math.max(needed, minDistance) * (1 + margin);
}
