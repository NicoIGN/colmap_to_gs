
import * as THREE from "three";

const SH_C0 = 0.28209479177387814;
const BYTES_PER_SPLAT = 32;

function sigmoid(value) {
  if (value >= 0) {
    return 1 / (1 + Math.exp(-value));
  }
  const e = Math.exp(value);
  return e / (1 + e);
}

function clampByte(value) {
  return Math.max(0, Math.min(255, Math.round(value)));
}

function encodeRotation(value) {
  return clampByte(128 + 127 * value);
}

function getWorldTransform(entity) {
  const matrix = new THREE.Matrix4().fromArray(
    Array.from(entity.getWorldTransform().data)
  );

  const position = new THREE.Vector3();
  const quaternion = new THREE.Quaternion();
  const scale = new THREE.Vector3();

  matrix.decompose(position, quaternion, scale);

  return { matrix, quaternion, scale };
}

function isInsideROI(point, roi, roiType) {
  if (!roi) return true;

  const delta = point.clone().sub(roi.center);

  if (roiType === "sphere") {
    return delta.length() <= roi.radius;
  }

  if (roiType === "box") {
    for (let i = 0; i < 3; i++) {
      if (
        Math.abs(delta.dot(roi.axes[i])) >
        roi.halfSizes[i]
      ) {
        return false;
      }
    }
    return true;
  }

  if (roiType === "box2d") {
    return (
      Math.abs(delta.dot(roi.axes[0])) <= roi.halfSizes[0] &&
      Math.abs(delta.dot(roi.axes[1])) <= roi.halfSizes[1]
    );
  }

  return true;
}

function getProperties(data) {
  const names = [
    "x", "y", "z",
    "scale_0", "scale_1", "scale_2",
    "f_dc_0", "f_dc_1", "f_dc_2",
    "opacity",
    "rot_0", "rot_1", "rot_2", "rot_3",
  ];

  const properties = {};

  for (const name of names) {
    properties[name] = data?.getProp?.(name);

    if (!properties[name]) {
      throw new Error(
        `Propriété GSplatData absente : ${name}`
      );
    }
  }

  const count = properties.x.length;

  for (const name of names) {
    if (properties[name].length !== count) {
      throw new Error(
        `Nombre de valeurs incohérent pour ${name}.`
      );
    }
  }

  return { properties, count };
}

function makeExportRotation(verticalAxis) {
  const z = new THREE.Vector3(0, 0, 1);
  const sourceVertical =
    verticalAxis && verticalAxis.lengthSq() >= 1e-12
      ? verticalAxis.clone().normalize()
      : z.clone();

  return new THREE.Quaternion().setFromUnitVectors(sourceVertical, z);
}

export async function exportSplat({
  layers,
  roi,
  roiType,
  radiusPercent,
  verticalAxis,
}) {
  if (!layers?.length) {
    throw new Error("Aucune couche de splats.");
  }

  const frameRotation = makeExportRotation(verticalAxis);

  // Le shader désactive le filtrage sphérique à 100 %.
  const filterActive =
    !!roi &&
    !(roiType === "sphere" && radiusPercent >= 100);

  const preparedLayers = layers.map((layer) => {
    const { properties, count } = getProperties(
      layer.gsplatData
    );

    const world = getWorldTransform(layer.entity);

    return {
      properties,
      count,
      world,
    };
  });

  // Première passe : compter les splats conservés.
  let outputCount = 0;

  const position = new THREE.Vector3();

  for (const layer of preparedLayers) {
    const p = layer.properties;

    for (let i = 0; i < layer.count; i++) {
      position.set(p.x[i], p.y[i], p.z[i]);
      position.applyMatrix4(layer.world.matrix);

      if (
        !filterActive ||
        isInsideROI(position, roi, roiType)
      ) {
        outputCount++;
      }
    }
  }

  if (!outputCount) {
    throw new Error("Aucun splat ne passe le filtre ROI.");
  }

  const buffer = new ArrayBuffer(
    outputCount * BYTES_PER_SPLAT
  );

  const view = new DataView(buffer);
  const bytes = new Uint8Array(buffer);

  let outputIndex = 0;

  const localPosition = new THREE.Vector3();
  const localRotation = new THREE.Quaternion();
  const worldPosition = new THREE.Vector3();
  const exportPosition = new THREE.Vector3();
  const exportRotation = new THREE.Quaternion();

  for (const layer of preparedLayers) {
    const p = layer.properties;
    const { matrix, quaternion, scale } = layer.world;

    for (let i = 0; i < layer.count; i++) {
      localPosition.set(p.x[i], p.y[i], p.z[i]);

      worldPosition
        .copy(localPosition)
        .applyMatrix4(matrix);

      if (
        filterActive &&
        !isInsideROI(worldPosition, roi, roiType)
      ) {
        continue;
      }

      exportPosition
        .copy(worldPosition)
        .applyQuaternion(frameRotation);

      const offset = outputIndex * BYTES_PER_SPLAT;

      // Position : float32 XYZ.
      view.setFloat32(offset, exportPosition.x, true);
      view.setFloat32(offset + 4, exportPosition.y, true);
      view.setFloat32(offset + 8, exportPosition.z, true);

      // Échelles : les valeurs PLY sont logarithmiques.
      for (let axis = 0; axis < 3; axis++) {
        const value = Math.exp(p[`scale_${axis}`][i]) *
          Math.abs(scale.getComponent(axis));

        view.setFloat32(
          offset + 12 + axis * 4,
          value,
          true
        );
      }

      // Couleurs : SH degré 0 vers RGB.
      for (let c = 0; c < 3; c++) {
        const value =
          0.5 + SH_C0 * p[`f_dc_${c}`][i];

        bytes[offset + 24 + c] = clampByte(value * 255);
      }

      // Opacité : logit vers alpha.
      bytes[offset + 27] = clampByte(
        sigmoid(p.opacity[i]) * 255
      );

      // Rotation locale -> monde -> repère d'export.
      // Convention quaternion : w, x, y, z.
      localRotation.set(
        p.rot_1[i],
        p.rot_2[i],
        p.rot_3[i],
        p.rot_0[i]
      ).normalize();

      exportRotation
        .copy(frameRotation)
        .multiply(quaternion)
        .multiply(localRotation)
        .normalize();

      bytes[offset + 28] = encodeRotation(exportRotation.w);
      bytes[offset + 29] = encodeRotation(exportRotation.x);
      bytes[offset + 30] = encodeRotation(exportRotation.y);
      bytes[offset + 31] = encodeRotation(exportRotation.z);

      outputIndex++;
    }
  }

  const blob = new Blob([buffer], {
    type: "application/octet-stream",
  });

  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");

  link.href = url;
  link.download = "export.splat";
  document.body.appendChild(link);
  link.click();
  link.remove();

  setTimeout(() => URL.revokeObjectURL(url), 60_000);

  return outputCount;
}
