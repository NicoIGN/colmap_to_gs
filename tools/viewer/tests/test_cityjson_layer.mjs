import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const geometry = await readFile(new URL("../html/viewer/cityjson-geometry.js", import.meta.url), "utf8");
const geometryUrl = `data:text/javascript;base64,${Buffer.from(geometry).toString("base64")}`;
const source = (await readFile(new URL("../html/viewer/cityjson-layer.js", import.meta.url), "utf8"))
  .replace('import * as pc from "playcanvas";', "const pc = globalThis.testCityPlayCanvas;")
  .replace('import { colmapBounds, getOverlayLayer } from "./colmap.js";',
    "const { colmapBounds, getOverlayLayer } = globalThis.testCityHelpers;")
  .replace('import { placementFor, worldPositions, frameFor } from "./lidar-layer.js";',
    "const { placementFor, worldPositions, frameFor } = globalThis.testCityHelpers;")
  .replace('from "./cityjson-geometry.js"', `from "${geometryUrl}"`);

globalThis.testCityPlayCanvas = {
  Color: class { fromString() { return this; } },
  ShaderMaterial: class { setParameter() {} update() {} destroy() {} },
  Mesh: class { setPositions() {} setNormals() {} update() {} destroy() {} },
  MeshInstance: class {},
  Entity: class { addComponent() {} setLocalEulerAngles() {} destroy() {} },
};
globalThis.testCityHelpers = {
  colmapBounds: () => ({ min: [0, 0, 0], max: [1, 1, 1] }),
  getOverlayLayer: () => ({ id: 1 }),
  placementFor: () => ({ mode: "local", note: "" }),
  worldPositions: ({ rel }) => rel,
  frameFor: () => null,
};
const { createCityJsonLayer } = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`
);
delete globalThis.testCityPlayCanvas;
delete globalThis.testCityHelpers;

test("CityJSON layer count follows successful imports, individual removals and clear", async () => {
  const counts = [];
  const groups = [];
  const layer = createCityJsonLayer({
    app: { root: { addChild() {} }, graphicsDevice: {} },
    setStatus() {},
    getFlipUp: () => false,
    registerGroup: (group) => { groups.push(group); return () => {}; },
    onLayerCountChanged: (count) => counts.push(count),
  });
  const city = JSON.stringify({
    type: "CityJSON", version: "2.0",
    CityObjects: { building: { type: "Building", geometry: [
      { type: "MultiSurface", lod: "1", boundaries: [[[0, 1, 2]]] },
    ] } },
    vertices: [[0, 0, 0], [1, 0, 0], [0, 0, 1]],
  });

  await assert.rejects(layer.loadText('{"type":"CityJSON","CityObjects":{},"vertices":[]}', "empty.json"));
  assert.deepEqual(counts, []);
  await layer.loadText(city, "one.json");
  await layer.loadText(city, "two.json");
  groups[0].onRemove();
  groups[1].onRemove();
  await layer.loadText(city, "three.json");
  layer.clear();
  assert.deepEqual(counts, [1, 2, 1, 0, 1, 0]);
});
