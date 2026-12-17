import assert from "node:assert/strict";
import { test } from "node:test";

import { fitDistanceToPoints } from "../html/viewer/point-fit.js";

const FORWARD = { x: 0, y: 1, z: 0 };
const RIGHT = { x: 1, y: 0, z: 0 };
const UP = { x: 0, y: 0, z: 1 };

test("distance fits the farthest point at the view edge plus margin", () => {
  const center = { x: 0, y: 0, z: 0 };
  // Points latéraux à ±2 m, profondeur nulle : demi-hauteur 1 m à 90° de fov, à distance D.
  const coordinates = [[-2, 2], [0, 0], [0, 0]];
  const distance = fitDistanceToPoints(coordinates, center,
    { forward: FORWARD, right: RIGHT, up: UP },
    { fovDeg: 90, aspect: 1, margin: 0 });
  // À 90°, tan(45°) = 1 : il faut D >= 2 pour que x = ±2 soit dans le cadre.
  assert.ok(Math.abs(distance - 2) < 1e-9);
});

test("points behind the centre push the camera back, never to zero depth", () => {
  const center = { x: 0, y: 0, z: 0 };
  const coordinates = [[0], [5], [0]];
  const distance = fitDistanceToPoints(coordinates, center,
    { forward: FORWARD, right: RIGHT, up: UP },
    { fovDeg: 60, aspect: 1.5, margin: 0, minDistance: 0.01 });
  // Point à +5 m devant le centre : D minimal (sans contrainte latérale) = minDistance.
  assert.equal(distance, 0.01);
});

test("empty selection returns null", () => {
  assert.equal(fitDistanceToPoints([[], [], []], { x: 0, y: 0, z: 0 },
    { forward: FORWARD, right: RIGHT, up: UP }, { fovDeg: 60, aspect: 1 }), null);
});
