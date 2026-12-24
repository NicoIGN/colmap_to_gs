
import * as pc from "playcanvas";

import * as THREE from "three";

import { getOverlayLayer } from "./colmap.js";

import { registerOverlayMaterial } from "./overlay-depth.js";

const SPHERE_SEGMENTS = 48;

const BOUNDS_COLOR = new pc.Color(1, 0.72, 0.12);

function makeMaterial() {
  const material = new pc.StandardMaterial();

  material.useLighting = false;

  material.emissive.copy(BOUNDS_COLOR);

  material.diffuse.copy(BOUNDS_COLOR);

  material.cull = pc.CULLFACE_NONE;

  material.depthWrite = false;

  material.blendType = pc.BLEND_NORMAL;

  registerOverlayMaterial(material, "vectors");

  material.update();

  return material;
}

function addSegment(out, a, b) {
  out.push(
    a.x, a.y, a.z,
    b.x, b.y, b.z
  );
}

function makeBoxSegments(
  center,
  axisX,
  axisY,
  axisZ,
  halfX,
  halfY,
  halfZ
) {
  const corners = [];

  for (const x of [-1, 1]) {
    for (const y of [-1, 1]) {
      for (const z of [-1, 1]) {
        corners.push(
          center.clone()
            .addScaledVector(axisX, x * halfX)
            .addScaledVector(axisY, y * halfY)
            .addScaledVector(axisZ, z * halfZ)
        );
      }
    }
  }

  const positions = [];

  for (let i = 0; i < 8; i++) {
    for (let j = i + 1; j < 8; j++) {
      const differences =
        Number((i & 1) !== (j & 1)) +
        Number((i & 2) !== (j & 2)) +
        Number((i & 4) !== (j & 4));

      if (differences === 1) {
        addSegment(positions, corners[i], corners[j]);
      }
    }
  }

  return positions;
}

function makeSphereSegments(center, radius) {
  const positions = [];

  // 4 méridiens répartis autour de l'axe Z.
  for (let meridian = 0; meridian < 4; meridian++) {
    const longitude = meridian * Math.PI / 4;

    for (let i = 0; i < SPHERE_SEGMENTS; i++) {
      const a = i / SPHERE_SEGMENTS * Math.PI * 2;
      const b = (i + 1) / SPHERE_SEGMENTS * Math.PI * 2;

      const point = (angle) => {
        const c = Math.cos(angle) * radius;
        const s = Math.sin(angle) * radius;

        return new THREE.Vector3(
          center.x + c * Math.cos(longitude),
          center.y + c * Math.sin(longitude),
          center.z + s
        );
      };

      addSegment(positions, point(a), point(b));
    }
  }

  // 4 parallèles aux latitudes -45°, -15°, +15° et +45°.
  const latitudes = [
    -Math.PI / 4,
    -Math.PI / 12,
    Math.PI / 12,
    Math.PI / 4,
  ];

  for (const latitude of latitudes) {
    const parallelRadius = radius * Math.cos(latitude);
    const parallelZ = radius * Math.sin(latitude);

    for (let i = 0; i < SPHERE_SEGMENTS; i++) {
      const a = i / SPHERE_SEGMENTS * Math.PI * 2;
      const b = (i + 1) / SPHERE_SEGMENTS * Math.PI * 2;

      const point = (angle) => new THREE.Vector3(
        center.x + Math.cos(angle) * parallelRadius,
        center.y + Math.sin(angle) * parallelRadius,
        center.z + parallelZ
      );

      addSegment(positions, point(a), point(b));
    }
  }

  return positions;
}

export function createSplatBounds(app) {
  const material = makeMaterial();

  const entity = new pc.Entity("Splat shrink bounds");

  const overlay = getOverlayLayer(app);

  let mesh = null;

  let visible = false;

  function ensureOverlayCameraLayers() {
    for (const camera of app.root.findComponents("camera")) {
      if (!camera.layers.includes(overlay.id)) {
        camera.layers = [...camera.layers, overlay.id];
      }
    }
  }

  entity.addComponent("render", {
    type: "asset",
    meshInstances: [],
    layers: [overlay.id],
  });

  app.root.addChild(entity);

  entity.enabled = false;

  function updateMesh(positions) {
    entity.render.meshInstances = [];

    if (mesh) {
      mesh.destroy();
      mesh = null;
    }

    if (!positions.length) {
      entity.enabled = false;
      return;
    }

    ensureOverlayCameraLayers();

    mesh = new pc.Mesh(app.graphicsDevice);

    mesh.setPositions(positions);

    mesh.update(pc.PRIMITIVE_LINES, true);

    const meshInstance = new pc.MeshInstance(mesh, material);

    meshInstance.cull = false;

    entity.render.meshInstances = [meshInstance];

    entity.enabled = visible;
  }

  function update({
    mode,
    percent,
    center,
    box,
    axis,
    u,
    v,
    halfSize,
    longitudinalMin,
    longitudinalMax,
  }) {
    if (!center || !box || box.isEmpty()) {
      updateMesh([]);
      return;
    }

    const scale = percent / 100;

    let positions;

    if (mode === "sphere") {
      const size = box.getSize(new THREE.Vector3());

      const radius = size.length() * 0.5 * scale;

      positions = makeSphereSegments(center, radius);

    } else if (mode === "box2d") {
      if (
        !axis || !u || !v || !halfSize ||
        !Number.isFinite(longitudinalMin) ||
        !Number.isFinite(longitudinalMax)
      ) {
        updateMesh([]);
        return;
      }

      // Repère transmis par app.js :
      // Z = axe principal.
      // X = profondeur du repère courant.
      // Y = axe transversal complémentaire.
      const axisZ = axis.clone().normalize();
      const axisX = u.clone().normalize();
      const axisY = v.clone().normalize();

      // Dimensions transversales réduites par le curseur.
      const halfX = halfSize.x * scale;
      const halfY = halfSize.y * scale;

      // Longueur suivant l'axe principal inchangée par le curseur.
      const longitudinalCenter =
        (longitudinalMin + longitudinalMax) * 0.5;

      const longitudinalHalfSize = Math.max(
        (longitudinalMax - longitudinalMin) * 0.5,
        1e-3
      );

      const prismCenter = center.clone()
        .addScaledVector(axisZ, longitudinalCenter);

      positions = makeBoxSegments(
        prismCenter,
        axisX,
        axisY,
        axisZ,
        halfX,
        halfY,
        longitudinalHalfSize
      );

    } else {
      const size = box.getSize(new THREE.Vector3());

      const half = size.multiplyScalar(0.5 * scale);

      positions = makeBoxSegments(
        center,
        new THREE.Vector3(1, 0, 0),
        new THREE.Vector3(0, 1, 0),
        new THREE.Vector3(0, 0, 1),
        half.x,
        half.y,
        half.z
      );
    }

    updateMesh(positions);
  }

  function setVisible(value) {
    visible = Boolean(value);

    if (visible) {
      ensureOverlayCameraLayers();
    }

    entity.enabled = visible && Boolean(mesh);
  }

  function dispose() {
    entity.destroy();

    if (mesh) {
      mesh.destroy();
      mesh = null;
    }

    material.destroy();
  }

  return { update, setVisible, dispose };
}
