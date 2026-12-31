import * as pc from "playcanvas";
import * as THREE from "three";
import { WORKBUFFER_UPDATE_ONCE } from "playcanvas";
import {
  createSceneImporter,
  filenameFromUrl,
  isSupportedSceneName,
} from "./viewer/import.js";

import { createLoadProgress } from "./viewer/progress.js";
import { createMemoryWatchdog } from "./viewer/memory.js";
import { createCollisionSystem } from "./viewer/collision.js";
import { createGifRecorder } from "./viewer/gif.js";
import { createNavigationSystem } from "./viewer/navigation.js";
import { createCompass } from "./viewer/compass.js";
import { createMeasurementSystem } from "./viewer/measurement.js";
import { createSceneTools } from "./viewer/scene-tools.js";
import { splatPlacement } from "./viewer/splat-alignment.js";
import { createColmapLayer, makePointMesh } from "./viewer/colmap.js";
import { collectDroppedFiles, directoryImportType, findSceneGeorefFile, hasColmapModel } from "./viewer/drop-files.js";
import { isImageFileName } from "./viewer/colmap-images.js";
import { createLayerManager } from "./viewer/layers.js";
import { createGpsLayer } from "./viewer/gps-layer.js";
import { createLidarLayer } from "./viewer/lidar-layer.js";
import { findFarthestAxisDepth, findPivotAtPixel, findVertexAtPixel } from "./viewer/pivot.js";
import { fitDistanceToPoints } from "./viewer/point-fit.js";
import { createFeaturePanel } from "./viewer/feature-panel.js";
import { setOverlayOcclusion } from "./viewer/overlay-depth.js";
import { createGpkgLayer, DEFAULT_WIRE_COLOR } from "./viewer/gpkg-layer.js";
import { createEnuFrame, layerPlacement } from "./viewer/georef.js";
import { createCityJsonLayer } from "./viewer/cityjson-layer.js";
import { isCityJsonText } from "./viewer/cityjson-geometry.js";
import { createSplatBounds } from "./viewer/splat-bounds.js";
import { exportSplat } from "./viewer/export-splat.js";

const $ = (id) => document.getElementById(id);
const container = $("viewer");
const params = new URLSearchParams(location.search);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const reportedMemory = Number(navigator.deviceMemory) || null;

const MAX_COLLISION_SPLATS =
  reportedMemory !== null && reportedMemory <= 4
    ? 500_000
    : 1_000_000;

const COLLISION_CONTROL_IDS = [
  "collisionEnabled",
  "collisionDensity",
  "collisionMargin",
];

const NAVIGATION_INPUT_BINDINGS = {
  look: { button: 0, modifier: null },
  arrows: {
    ArrowUp: "forward",
    ArrowDown: "backward",
    ArrowLeft: "left",
    ArrowRight: "right",
  },
};

const sceneBox = new THREE.Box3();
const splatBox = new THREE.Box3();
const colmapBox = new THREE.Box3();
const lidarBox = new THREE.Box3();
const wireBox = new THREE.Box3();
const hasFreeData = () => !colmapBox.isEmpty() || !lidarBox.isEmpty() || !wireBox.isEmpty();
// Toute couche enregistrée (GPX compris) doit survivre à la pose d'un splat.
const hasAnyLayer = () => hasFreeData() || (layerManager?.size ?? 0) > 0;
const sceneCenter = new THREE.Vector3();

const principalAxes = {
  x: new THREE.Vector3(1, 0, 0),
  y: new THREE.Vector3(0, 1, 0),
  z: new THREE.Vector3(0, 0, 1),
  custom: new THREE.Vector3(0, 1, 0),
};

// Verticale de référence enregistrée dans le repère monde.
// null tant que l'utilisateur ne l'a pas définie.
let savedVerticalAxis = null;

function setSavedVerticalAxis(axis) {
  if (!axis || axis.lengthSq() < 1e-12) {
    throw new Error("Impossible d'enregistrer une verticale invalide.");
  }
  savedVerticalAxis = axis.clone().normalize();
}

function getSavedVerticalAxis() {
  return savedVerticalAxis?.clone() ?? null;
}

const camera = new THREE.PerspectiveCamera(50, 1, 0.01, 1000);
camera.position.set(0, 0, 5);
camera.up.set(0, 1, 0);

const target = new THREE.Vector3();

let app = null;
let cameraEntity = null;
let splatEntity = null;
let splatPointsMode = false;
let picker = null;
let layerManager = null;
let centers = null;
const splatLayers = [];

let loadedFileSource = null;
let loadedFileName = null;
let loadedFileIsLocal = false;

let sceneReady = false;
let isLoading = false;
let fatalError = false;
let disposed = false;

let sceneRadius = 1;
let sceneCount = 0;
let collisionBlockedReason = "";
let nextSplatLayerId = 0;

let pendingCamera = params.get("camera_pos");
let pendingUp = params.get("camera_up");

let pickSerial = 0;
let pivotSerial = 0;
let picking = false;

let navigation = null;
let compass = null;
let splatBounds = null;
let collision = null;
let gifRecorder = null;
let measurement = null;
let memoryWatchdog = null;
let sceneTools = null;
// variable globale
let colmapLayer = null;
let gpsLayer = null;
let lidarLayer = null;
let gpkgLayer = null;
let cityLayer = null;


const canvas = document.createElement("canvas");
canvas.setAttribute("aria-label", "Vue 3D des Gaussian Splats");
container.appendChild(canvas);

const progress = createLoadProgress(container);

function uiIsBlocked() {
  return Boolean(
    isLoading ||
    fatalError ||
    gifRecorder?.state.encoding ||
    gifRecorder?.state.finalizing
  );
}

const canDefineVertical = () =>
  !!app &&
  !disposed &&
  (sceneReady || hasFreeData()) &&
  !uiIsBlocked();

const canNavigate = () =>
  canDefineVertical() &&
  !picking &&
  !measurement?.isActive();

/**
 * Compatibilité avec les modules existants :
 * setStatus(message, true) reste une erreur.
 * Accepte aussi "warning", "success" et "info".
 */
function setStatus(message, level = false) {
  if (disposed) return;

  const element = $("status");
  if (!element) return;

  const severity =
    level === true
      ? "error"
      : ["error", "warning", "success"].includes(level)
        ? level
        : "info";

  element.textContent = message;
  element.dataset.level = severity;

  for (const name of ["error", "warning", "success"]) {
    element.classList.toggle(name, severity === name);
  }
}

function loadingStep(message, fraction = null, detail = "") {
  if (disposed) return;
  setStatus(message);
  progress.update(message, fraction, detail);
}

function getPrincipalAxisName() {
  const value = $("principalAxis").value;
  return Object.hasOwn(principalAxes, value) ? value : "z";
}

function getPrincipalAxis() {
  return principalAxes[getPrincipalAxisName()];
}

function getPrincipalAxisLabel() {
  const name = getPrincipalAxisName();
  return name === "custom" ? "personnalisé" : name.toUpperCase();
}

function setPrincipalAxis(axis) {
  principalAxes.custom.copy(axis).normalize();

  $("customPrincipalAxis").disabled = false;
  $("principalAxis").value = "custom";
  measurement?.reset();
  updatePrincipalAxisHelp();

  if (splatLayers.length) {
    const coordinates = gatherSplatCoordinates(splatLayers);
    updateSplat2DDistribution(coordinates);

    for (const layer of splatLayers) {
      applySplatOpacity(layer);
    }

    updateSplatBounds();
  }
}

function updatePrincipalAxisHelp() {
  const axis = getPrincipalAxisLabel();

  $("principalAxisHelp").dataset.tip =
    getPrincipalAxisName() === "custom"
      ? "Verticale définie depuis le haut de la vue, passant par le point visé au centre."
      : `Axe ${axis} du monde, passant par le point visé au centre.`;

  $("orbitPrincipalNegative").title =
    `Maintenir : rotation négative autour de l’axe ${axis}`;

  $("orbitPrincipalPositive").title =
    `Maintenir : rotation positive autour de l’axe ${axis}`;
}

function hexToColor(hex) {
  const n = parseInt(hex.slice(1), 16);
  return new pc.Color(
    ((n >> 16) & 255) / 255,
    ((n >> 8) & 255) / 255,
    (n & 255) / 255
  );
}

// Les matériaux splat sont créés par le moteur par caméra et par couche :
// on réapplique l'option à chaque frame pour suivre leur recréation.
function applySplatDepthWrite() {
  const enabled = $("splatOcclusion").checked;
  const director = app?.renderer?.gsplatDirector;
  for (const cameraData of director?.camerasMap?.values() ?? []) {
    for (const layerData of cameraData.layersMap?.values() ?? []) {
      const material = layerData.gsplatManager?.material;
      if (material && material.depthWrite !== enabled) material.depthWrite = enabled;
    }
  }
}

function applyOverlayOcclusion() {
  setOverlayOcclusion("vectors", $("splatOcclusion").checked);
  setOverlayOcclusion("colmap", $("colmapOcclusion").checked);
}

function applyBackgroundColor() {
  const hex = $("backgroundColor").value;
  document.body.style.background = hex;
  if (cameraEntity) cameraEntity.camera.clearColor = hexToColor(hex);
}

function updateKeyboardHelp() {
  if ($("help")) {
    $("help").textContent =
      "Clic gauche-glisser : tourner autour de la cible · " +
      "Flèches ou ZQSD/WASD : se déplacer · " +
      "Clic droit-glisser : déplacement latéral · " +
      "Ctrl + clic droit-glisser : regarder sur place · " +
      "Clic milieu-glisser : déplacement latéral · " +
      "Ctrl + clic gauche-glisser : zoom sur les points 3D du rectangle · " +
      "Molette : avancer/reculer · Maj + clic : mesurer · R : cadrer";
  }
}

function refreshUI() {
  if (disposed) return;

  const blocked = uiIsBlocked();

  document.querySelectorAll(
    "#panel button, #panel input, #panel select, #panel textarea"
  ).forEach((element) => {
      // Ces éléments sont gérés par colmapLayer.refreshUI()
      if (
        element.id === "togglePanel" ||
        element.id === "colmapPointSize" ||
        element.id === "colmapCameraSize" ||
        element.id === "cityRoofOpacity" ||
        element.id === "cityFacadeOpacity" ||
        element.id === "facadeNearSplats"
      ) {
        return;
      }

      element.disabled = blocked;
    });

  $("defineVertical").disabled = !canDefineVertical();
  for (const id of COLLISION_CONTROL_IDS) {
    const element = $(id);
    if (!element) continue;

    element.disabled = blocked || Boolean(collisionBlockedReason);

    if (collisionBlockedReason) {
      element.title = collisionBlockedReason;
    } else {
      element.removeAttribute("title");
    }
  }

    sceneTools?.refreshUI();
    colmapLayer?.refreshUI();
    gpsLayer?.refreshUI(blocked);
    gifRecorder?.updateUI(sceneReady);
}

function collisionIsEnabled() {
  return !collisionBlockedReason && $("collisionEnabled").checked;
}

function disableCollisionForMemory(reason) {
  collisionBlockedReason = reason;
  $("collisionEnabled").checked = false;

  collision?.reset();
  collision?.setCollisionStatus(reason);
  navigation?.clearNavigation();
  refreshUI();

  if (!isLoading) setStatus(reason, "warning");

  console.warn("[Memory watchdog]", reason);
}

function enforceCollisionBudget() {
  collisionBlockedReason = "";

  if (sceneCount <= MAX_COLLISION_SPLATS) return;

  collisionBlockedReason =
    "Anticollision désactivée pour limiter la mémoire : " +
    `${sceneCount.toLocaleString("fr-FR")} splats, seuil de ` +
    `${MAX_COLLISION_SPLATS.toLocaleString("fr-FR")}.`;

  $("collisionEnabled").checked = false;
  collision.reset();
  collision.setCollisionStatus(collisionBlockedReason);
}

async function prepareCollision() {
  memoryWatchdog?.check("avant construction anticollision");

  if (!collisionIsEnabled()) return;

  loadingStep("Préparation de l’anticollision…");
  await sleep(0);

  if (disposed || !collisionIsEnabled()) return;

  try {
    await collision.buildGrid({
      onProgress(fraction, message) {
        memoryWatchdog?.check("construction anticollision");

        if (!disposed && !memoryWatchdog?.collisionBlocked) {
          progress.update(message, fraction);
        }
      },
    });

    if (!disposed && collisionIsEnabled()) {
      collision.checkCurrentCollisionPosition(true);
    }
  } catch (error) {
    if (disposed) return;

    $("collisionEnabled").checked = false;
    collision.reset();

    if (memoryWatchdog?.collisionBlocked) {
      collisionBlockedReason = memoryWatchdog.reason;
      collision.setCollisionStatus(collisionBlockedReason);
    } else {
      collision.setCollisionStatus(
        `Anticollision indisponible : ${error?.message || error}`,
        true
      );
    }
  } finally {
    refreshUI();
  }
}

function updateClipping() {
  const distance = camera.position.distanceTo(target);

  camera.near = Math.max(
    Math.min(distance, sceneRadius) * 1e-4,
    1e-6
  );

  camera.far = Math.max(
    camera.near * 100,
    camera.position.distanceTo(sceneCenter) + sceneRadius * 4,
    distance * 2
  );

  camera.updateProjectionMatrix();
}

function refreshSplatFilterOffset() {
  if (splatFilterTranslation === 0) return;

  for (const layer of splatLayers) {
    applySplatOpacity(layer);
  }

  updateSplatBounds();
}

function syncCamera() {
  camera.lookAt(target);
  camera.updateMatrixWorld(true);
  
  if (
    splatRadiusPercent < 100 &&
    splatRoi.reference &&
    splatRoi.type !== SPLAT_ROI_TYPES.SPHERE
  ) {
    const axes =
      splatRoi.type === SPLAT_ROI_TYPES.BOX_3D
        ? splatRoi.reference.axes
        : [splatRoi.reference.u, splatRoi.reference.v];

    splatRoi.shrinkAxis = getSplatRadiusAxisIndex(axes);
  }
  
  updateClipping();
  refreshSplatFilterOffset();
  const cameraWorld = camera.matrixWorld.elements;

  compass?.update(
    navigation?.getNorthScreenAngle() ?? 0,
    {
      x: cameraWorld[0],
      y: cameraWorld[1],
      z: cameraWorld[2],
    },
    {
      x: cameraWorld[4],
      y: cameraWorld[5],
      z: cameraWorld[6],
    }
  );

  if (!cameraEntity) return;

  cameraEntity.setPosition(
    camera.position.x,
    camera.position.y,
    camera.position.z
  );

  const q = camera.quaternion;
  cameraEntity.setRotation(q.x, q.y, q.z, q.w);

  cameraEntity.camera.fov = camera.fov;
  cameraEntity.camera.horizontalFov = false;
  cameraEntity.camera.nearClip = camera.near;
  cameraEntity.camera.farClip = camera.far;
}

function resizeViewer() {
  if (!app || disposed) return;

  const width = Math.max(1, container.clientWidth);
  const height = Math.max(1, container.clientHeight);

  app.resizeCanvas(width, height);

  camera.aspect = width / height;
  camera.updateProjectionMatrix();

  syncCamera();
  requestGifCapture();
}

function nextRenderedFrame() {
  if (!app || disposed) {
    return Promise.reject(
      new DOMException("Viewer fermé.", "AbortError")
    );
  }

  const currentApp = app;

  return new Promise((resolve, reject) => {
    function cleanup() {
      currentApp.off("postrender", onFrame);
      window.removeEventListener("pagehide", onHide);
    }

    function onFrame() {
      cleanup();
      resolve();
    }

    function onHide(event) {
      if (event.persisted) return;
      cleanup();
      reject(new DOMException("Viewer fermé.", "AbortError"));
    }

    currentApp.once("postrender", onFrame);
    window.addEventListener("pagehide", onHide);
  });
}

function cameraCaptureSignature() {
  return [
    ...camera.position.toArray(),
    ...camera.quaternion.toArray(),
    ...target.toArray(),
    canvas.width,
    canvas.height,
    Number($("flipUp").checked),
  ].map((value) => Number(value).toPrecision(8)).join(",");
}

function requestGifCapture() {
  if (!disposed) {
    gifRecorder?.requestCapture(cameraCaptureSignature());
  }
}

// Couleur de base d'un splat : SH degré 0 (f_dc) convertie en RGB, comme le rendu gsplat.
const SH_C0 = 0.28209479177387814;

function splatColors(gsplatData) {
  const dc = [0, 1, 2].map((c) => gsplatData?.getProp?.(`f_dc_${c}`));
  if (dc.some((values) => !values)) return null;
  const count = dc[0].length;
  const colors = new Float32Array(count * 3);
  for (let i = 0; i < count; i++) {
    for (let c = 0; c < 3; c++) {
      colors[i * 3 + c] = Math.min(1, Math.max(0, 0.5 + SH_C0 * dc[c][i]));
    }
  }
  return colors;
}

// Affiche les centres des splats en points (comme le LiDAR) à la place du rendu gsplat.
function applySplatRenderMode(layer) {
  if (splatPointsMode && !layer.pointsEntity) {
    layer.pointsResource = makePointMesh(app, layer.centers, layer.colors ?? new Float32Array(0), 2);
    layer.pointsEntity = new pc.Entity(`Splat points · ${layer.name}`);
    layer.pointsEntity.addComponent("render", {
      type: "asset",
      meshInstances: [layer.pointsResource.meshInstance],
    });
    layer.entity.addChild(layer.pointsEntity);
  }
  if (layer.entity.gsplat) layer.entity.gsplat.enabled = !splatPointsMode;
  if (layer.pointsEntity) layer.pointsEntity.enabled = splatPointsMode;
}

// Opacité globale appliquée à l'écriture des splats dans le work buffer
// (uniform modifiable sans recompilation).

// Opacité globale et filtrage spatial des splats dans le work buffer.
const SPLAT_OPACITY_MODIFIER = {

  glsl: `

uniform float uSplatOpacity;

uniform float uSplatFilterMode;

uniform vec4 uSplatWorldX;
uniform vec4 uSplatWorldY;
uniform vec4 uSplatWorldZ;

uniform vec3 uSplatBoxX;
uniform vec3 uSplatBoxY;
uniform vec3 uSplatBoxZ;
uniform vec3 uSplatBoxHalfSize;

uniform vec3 uSplatFilterCenter;
uniform float uSplatFilterRadius;

uniform vec3 uSplatFilterAxis;
uniform vec3 uSplatFilterU;
uniform vec3 uSplatFilterV;
uniform vec2 uSplatFilterHalfSize;

void modifySplatCenter(inout vec3 center) {}

void modifySplatRotationScale(
  vec3 originalCenter,
  vec3 modifiedCenter,
  inout vec4 rotation,
  inout vec3 scale
) {}

void modifySplatColor(vec3 center, inout vec4 color) {

  color.a *= uSplatOpacity;

  // Désactivation uniquement du filtrage sphérique à 100 %.
  if (uSplatFilterMode < 0.5 && uSplatFilterRadius < 0.0) return;

  vec4 localCenter = vec4(center, 1.0);

  vec3 worldCenter = vec3(
    dot(localCenter, uSplatWorldX),
    dot(localCenter, uSplatWorldY),
    dot(localCenter, uSplatWorldZ)
  );

  bool outside;

  if (uSplatFilterMode < 0.5) {

    // Mode sphérique.
    outside =
      distance(worldCenter, uSplatFilterCenter) >
      uSplatFilterRadius;

  } else if (uSplatFilterMode < 1.5) {

    // Mode pavé rectangulaire 3D orienté.
    vec3 delta = worldCenter - uSplatFilterCenter;

    float x = abs(dot(delta, uSplatBoxX));
    float y = abs(dot(delta, uSplatBoxY));
    float z = abs(dot(delta, uSplatBoxZ));

    outside =
      x > uSplatBoxHalfSize.x ||
      y > uSplatBoxHalfSize.y ||
      z > uSplatBoxHalfSize.z;

  } else {

    // Mode pavé rectangulaire 2D orienté.
    // Les axes U et V sont tournés avec le pavé.
    vec3 delta = worldCenter - uSplatFilterCenter;

    float u = abs(dot(delta, uSplatFilterU));
    float v = abs(dot(delta, uSplatFilterV));

    outside =
      u > uSplatFilterHalfSize.x ||
      v > uSplatFilterHalfSize.y;
  }

  if (outside) {
    color.a = 0.0;
  }
}

`,

  wgsl: `

uniform uSplatOpacity: f32;

uniform uSplatFilterMode: f32;

uniform uSplatWorldX: vec4f;
uniform uSplatWorldY: vec4f;
uniform uSplatWorldZ: vec4f;

uniform uSplatBoxX: vec3f;
uniform uSplatBoxY: vec3f;
uniform uSplatBoxZ: vec3f;
uniform uSplatBoxHalfSize: vec3f;

uniform uSplatFilterCenter: vec3f;
uniform uSplatFilterRadius: f32;

uniform uSplatFilterAxis: vec3f;
uniform uSplatFilterU: vec3f;
uniform uSplatFilterV: vec3f;
uniform uSplatFilterHalfSize: vec2f;

fn modifySplatCenter(center: ptr<function, vec3f>) {}

fn modifySplatRotationScale(
  originalCenter: vec3f,
  modifiedCenter: vec3f,
  rotation: ptr<function, vec4f>,
  scale: ptr<function, vec3f>
) {}

fn modifySplatColor(center: vec3f, color: ptr<function, vec4f>) {

  (*color).a = (*color).a * uniform.uSplatOpacity;

  // Désactivation uniquement du filtrage sphérique à 100 %.
  if (
    uniform.uSplatFilterMode < 0.5 &&
    uniform.uSplatFilterRadius < 0.0
  ) {
    return;
  }

  let localCenter = vec4f(center, 1.0);

  let worldCenter = vec3f(
    dot(localCenter, uniform.uSplatWorldX),
    dot(localCenter, uniform.uSplatWorldY),
    dot(localCenter, uniform.uSplatWorldZ)
  );

  var outside = false;

  if (uniform.uSplatFilterMode < 0.5) {

    // Mode sphérique.
    outside = distance(
      worldCenter,
      uniform.uSplatFilterCenter
    ) > uniform.uSplatFilterRadius;

  } else if (uniform.uSplatFilterMode < 1.5) {

    // Mode pavé rectangulaire 3D orienté.
    let delta = worldCenter - uniform.uSplatFilterCenter;

    let x = abs(dot(delta, uniform.uSplatBoxX));
    let y = abs(dot(delta, uniform.uSplatBoxY));
    let z = abs(dot(delta, uniform.uSplatBoxZ));

    outside =
      x > uniform.uSplatBoxHalfSize.x ||
      y > uniform.uSplatBoxHalfSize.y ||
      z > uniform.uSplatBoxHalfSize.z;

  } else {

    // Mode pavé rectangulaire 2D orienté.
    // Les axes U et V sont tournés avec le pavé.
    let delta = worldCenter - uniform.uSplatFilterCenter;

    let u = abs(dot(delta, uniform.uSplatFilterU));
    let v = abs(dot(delta, uniform.uSplatFilterV));

    outside =
      u > uniform.uSplatFilterHalfSize.x ||
      v > uniform.uSplatFilterHalfSize.y;
  }

  if (outside) {
    (*color).a = 0.0;
  }
}

`,

};


let splatOpacity = 1;
let splatRadiusPercent = 100;
let splatFilterMode = "box";
let splatFilterAxis = new THREE.Vector3(1, 0, 0);
let splatFilterU = new THREE.Vector3(0, 1, 0);
let splatFilterV = new THREE.Vector3(0, 0, 1);
let splatFilterCenter = new THREE.Vector3();
let splatFilterAxisMin = -1;
let splatFilterAxisMax = 1;

let splatFilterHalfSize = new THREE.Vector2(1, 1);

let splatFilterRotationDeg = 0;
let splatFilterTranslation = 0;

// Repère initial du pavé 2D, avant rotation.
let splatFilterBaseAxis = new THREE.Vector3(1, 0, 0);
let splatFilterBaseU = new THREE.Vector3(0, 1, 0);
let splatFilterBaseV = new THREE.Vector3(0, 0, 1);

// Repère effectif du pavé 3D.
let splatFilterBoxX = new THREE.Vector3(1, 0, 0);
let splatFilterBoxY = new THREE.Vector3(0, 1, 0);
let splatFilterBoxZ = new THREE.Vector3(0, 0, 1);

// ROI paramétrique : géométrie de référence et géométrie effective.
const SPLAT_ROI_TYPES = Object.freeze({
  SPHERE: "sphere",
  BOX_3D: "box",
  BOX_2D: "box2d",
});

let splatRoi = {
  type: SPLAT_ROI_TYPES.BOX_3D,
  references: {
    box: null,
    box2d: null,
    sphere: null,
  },
  reference: null,
  geometry: null,
  shrinkAxis: -1,
};

function cloneSplatRoiVector(vector) {
  return vector.clone();
}

function cloneSplatRoiReference(reference) {
  if (!reference) return null;

  return {
    ...reference,
    center: reference.center?.clone(),
    axisX: reference.axisX?.clone(),
    axisY: reference.axisY?.clone(),
    axisZ: reference.axisZ?.clone(),
    axis: reference.axis?.clone(),
    u: reference.u?.clone(),
    v: reference.v?.clone(),
    halfSize: reference.halfSize?.clone(),
  };
}

function getSplatRoiBoxPoints(center, axes, halfSizes) {
  const points = [];

  for (const x of [-1, 1]) {
    for (const y of [-1, 1]) {
      for (const z of [-1, 1]) {
        points.push(
          center.clone()
            .addScaledVector(axes[0], x * halfSizes[0])
            .addScaledVector(axes[1], y * halfSizes[1])
            .addScaledVector(axes[2], z * halfSizes[2])
        );
      }
    }
  }

  return points;
}

function rebuildSplatRoi() {
  const reference = splatRoi.reference;

  if (!reference) {
    splatRoi.geometry = null;
    return;
  }

  const percent = THREE.MathUtils.clamp(
    splatRadiusPercent / 100,
    0,
    1
  );

  if (splatRoi.type === SPLAT_ROI_TYPES.SPHERE) {
    splatRoi.geometry = {
      center: reference.center.clone(),
      radius: reference.radius * percent,
    };
    return;
  }

  if (splatRoi.type === SPLAT_ROI_TYPES.BOX_3D) {
    const halfSizes = reference.halfSizes.slice();

    if (splatRoi.shrinkAxis >= 0) {
      halfSizes[splatRoi.shrinkAxis] *= percent;
    }

    splatRoi.geometry = {
      center: reference.center.clone(),
      axes: reference.axes.map((axis) => axis.clone()),
      halfSizes,
      points: getSplatRoiBoxPoints(
        reference.center,
        reference.axes,
        halfSizes
      ),
    };
    return;
  }

  if (splatRoi.type === SPLAT_ROI_TYPES.BOX_2D) {
    const halfSizes = reference.halfSizes.slice();

    if (splatRoi.shrinkAxis >= 0) {
      halfSizes[splatRoi.shrinkAxis] *= percent;
    }

    const center = reference.center.clone()
      .addScaledVector(
        reference.axis,
        (reference.longitudinalMin + reference.longitudinalMax) * 0.5
      );

    const axes = [
      reference.u,
      reference.v,
      reference.axis,
    ];

    const effectiveHalfSizes = [
      halfSizes[0],
      halfSizes[1],
      Math.max(
        (reference.longitudinalMax - reference.longitudinalMin) * 0.5,
        1e-3
      ),
    ];

    splatRoi.geometry = {
      center,
      axes: axes.map((axis) => axis.clone()),
      halfSizes: effectiveHalfSizes,
      points: getSplatRoiBoxPoints(
        center,
        axes,
        effectiveHalfSizes
      ),
    };
  }
}


function selectSplatRoiMode() {
  splatRoi.type = splatFilterMode;

  splatRoi.reference =
    splatRoi.references[splatFilterMode] ?? null;

  splatRoi.shrinkAxis = -1;

  rebuildSplatRoi();
}

function updateSplatRotationAxes() {
  const rotationAxis = (
    getSavedVerticalAxis() ??
    new THREE.Vector3(0, 0, 1)
  ).normalize();

  const quaternion = new THREE.Quaternion()
    .setFromAxisAngle(
      rotationAxis,
      THREE.MathUtils.degToRad(splatFilterRotationDeg)
    );

  // Repère du pavé 3D : rotation des axes XYZ.
  splatFilterBoxX
    .set(1, 0, 0)
    .applyQuaternion(quaternion)
    .normalize();

  splatFilterBoxY
    .set(0, 1, 0)
    .applyQuaternion(quaternion)
    .normalize();

  splatFilterBoxZ
    .set(0, 0, 1)
    .applyQuaternion(quaternion)
    .normalize();

  // Repère du pavé 2D : rotation des trois axes.
  splatFilterAxis
    .copy(splatFilterBaseAxis)
    .applyQuaternion(quaternion)
    .normalize();

  splatFilterU
    .copy(splatFilterBaseU)
    .applyQuaternion(quaternion)
    .normalize();

  splatFilterV
    .copy(splatFilterBaseV)
    .applyQuaternion(quaternion)
    .normalize();
}


function getSplatRadiusAxisIndex(axes) {
  camera.updateMatrixWorld(true);

  const cameraRight = new THREE.Vector3()
    .setFromMatrixColumn(camera.matrixWorld, 0)
    .normalize();

  let bestIndex = -1;
  let bestDot = -1;

  for (let i = 0; i < axes.length; i++) {
    const dot = Math.abs(
      cameraRight.dot(axes[i].clone().normalize())
    );

    if (dot > bestDot) {
      bestDot = dot;
      bestIndex = i;
    }
  }

  return bestIndex;
}


function getSplatFilterOffsetCenter() {
  return splatFilterCenter.clone();
}

function updateSplatRotationControl() {
  const enabled =
    $("showSplatShrinkBox").checked &&
    ["box", "box2d"].includes(splatFilterMode);

  $("splatRotation").disabled = !enabled;
  $("splatRotationValue").value = `${splatFilterRotationDeg}°`;
}

function setSplatRotation(value) {
  splatFilterRotationDeg = THREE.MathUtils.clamp(
    Number(value),
    -90,
    90
  );

  updateSplatRotationControl();

  // Calcul des axes effectifs depuis les repères initiaux.
  // Pas de rotation cumulative.
  updateSplatRotationAxes();

  // Reporter la rotation dans la référence active.
  if (
    splatRoi.type === SPLAT_ROI_TYPES.BOX_3D &&
    splatRoi.reference
  ) {
    splatRoi.reference.axes = [
      splatFilterBoxX.clone(),
      splatFilterBoxY.clone(),
      splatFilterBoxZ.clone(),
    ];
  } else if (
    splatRoi.type === SPLAT_ROI_TYPES.BOX_2D &&
    splatRoi.reference
  ) {
    splatRoi.reference.axis = splatFilterAxis.clone();
    splatRoi.reference.u = splatFilterU.clone();
    splatRoi.reference.v = splatFilterV.clone();
  }

  // Reconstruire la géométrie effective depuis la référence.
  rebuildSplatRoi();

  for (const layer of splatLayers) {
    applySplatOpacity(layer);
  }

  updateSplatBounds();
}

function updateSplatTranslationControl() {
  const enabled = $("showSplatShrinkBox").checked;

  $("splatTranslation").disabled = !enabled;

  $("splatTranslationValue").value =
    `${Math.round(splatFilterTranslation * 100)} %`;
}

function setSplatTranslation(value) {
  const nextTranslation = THREE.MathUtils.clamp(
    Number(value),
    -0.5,
    0.5
  );

  const delta = nextTranslation - splatFilterTranslation;
  if (delta === 0 || !splatRoi.reference) return;

  updateSplatRotationAxes();
  camera.updateMatrixWorld(true);

  // Droite de l'écran dans le repère monde.
  const cameraRight = new THREE.Vector3()
    .setFromMatrixColumn(camera.matrixWorld, 0)
    .normalize();

  const reference = splatRoi.reference;
  let halfExtent;

  if (splatRoi.type === SPLAT_ROI_TYPES.SPHERE) {
    halfExtent = reference.radius;
  } else if (splatRoi.type === SPLAT_ROI_TYPES.BOX_2D) {
    const halfU = reference.halfSizes[0];
    const halfV = reference.halfSizes[1];
    const halfAxis = Math.max(
      (reference.longitudinalMax - reference.longitudinalMin) * 0.5,
      1e-3
    );

    halfExtent =
      Math.abs(cameraRight.dot(reference.u)) * halfU +
      Math.abs(cameraRight.dot(reference.v)) * halfV +
      Math.abs(cameraRight.dot(reference.axis)) * halfAxis;
  } else {
    halfExtent =
      Math.abs(cameraRight.dot(reference.axes[0])) * reference.halfSizes[0] +
      Math.abs(cameraRight.dot(reference.axes[1])) * reference.halfSizes[1] +
      Math.abs(cameraRight.dot(reference.axes[2])) * reference.halfSizes[2];
  }

  // Appliquer le déplacement supplémentaire au centre de référence.
  const distance = delta * 2 * halfExtent;
  const displacement = cameraRight.multiplyScalar(distance);

  reference.center.add(displacement);

  // Synchroniser le centre utilisé par les calculs de distribution.
  splatFilterCenter.copy(reference.center);

  // Mémoriser la nouvelle valeur du curseur.
  splatFilterTranslation = nextTranslation;
  updateSplatTranslationControl();

  // Reconstruire depuis la référence, sans accumulation.
  rebuildSplatRoi();

  for (const layer of splatLayers) {
    applySplatOpacity(layer);
  }

  updateSplatBounds();
}

function getSplatFilterBounds() {
  if (
    splatBox.isEmpty() ||
    !$("showSplatShrinkBox").checked ||
    splatRadiusPercent >= 100
  ) {
    return sceneBox;
  }

  const geometry = splatRoi.geometry;

  if (!geometry) {
    return sceneBox;
  }

  if (splatRoi.type === SPLAT_ROI_TYPES.SPHERE) {
    const radius = geometry.radius;
    const extent = new THREE.Vector3(radius, radius, radius);

    return new THREE.Box3(
      geometry.center.clone().sub(extent),
      geometry.center.clone().add(extent)
    );
  }

  return geometry.points;
}

function updateSplatBounds() {
  splatBounds?.update(splatRoi);
}


function updateSplatRadiusValue() {
  $("splatRadiusValue").value = `${splatRadiusPercent} %`;
}

function setSplatRadius(value) {
  const previousPercent = splatRadiusPercent;

  splatRadiusPercent = value;

  // Première réduction : mémorisation de l'axe choisi.
  if (
    splatRoi.type !== SPLAT_ROI_TYPES.SPHERE &&
    previousPercent >= 100 &&
    splatRadiusPercent < 100
  ) {
    if (splatRoi.type === SPLAT_ROI_TYPES.BOX_3D) {
      splatRoi.shrinkAxis = getSplatRadiusAxisIndex(
        splatRoi.reference.axes
      );
    } else if (splatRoi.type === SPLAT_ROI_TYPES.BOX_2D) {
      splatRoi.shrinkAxis = getSplatRadiusAxisIndex([
        splatRoi.reference.u,
        splatRoi.reference.v,
      ]);
    }
  }

  // Retour à la géométrie complète.
  if (splatRadiusPercent >= 100) {
    splatRoi.shrinkAxis = -1;
  }

  // Reconstruction depuis la référence, sans accumulation.
  rebuildSplatRoi();

  updateSplatRadiusValue();

  for (const layer of splatLayers) {
    applySplatOpacity(layer);
  }

  updateSplatBounds();
}


function applySplatOpacity(layer) {
  const gsplat = layer.entity.gsplat;

  if (!gsplat || splatBox.isEmpty()) return;

  const geometry = splatRoi.geometry;

  if (!geometry) return;

  const mode =
    splatRoi.type === SPLAT_ROI_TYPES.SPHERE ? 0
    : splatRoi.type === SPLAT_ROI_TYPES.BOX_3D ? 1
    : 2;

  // Repère géométrique effectif.
  const axes = geometry.axes ?? [
    splatFilterBoxX,
    splatFilterBoxY,
    splatFilterBoxZ,
  ];

  const halfSizes = geometry.halfSizes ?? [0, 0, 0];

  // Transformation des coordonnées locales du calque vers le monde.
  const m = layer.entity.getWorldTransform().data;

  gsplat.setParameter("uSplatOpacity", splatOpacity);

  gsplat.setParameter("uSplatFilterMode", mode);

  gsplat.setParameter("uSplatWorldX", [
    m[0], m[4], m[8], m[12],
  ]);

  gsplat.setParameter("uSplatWorldY", [
    m[1], m[5], m[9], m[13],
  ]);

  gsplat.setParameter("uSplatWorldZ", [
    m[2], m[6], m[10], m[14],
  ]);

  // Centre effectif.
  gsplat.setParameter("uSplatFilterCenter", [
    geometry.center.x,
    geometry.center.y,
    geometry.center.z,
  ]);

  // Rayon : -1 désactive le filtrage sphérique à 100 %.
  const radius = mode === 0
    ? (splatRadiusPercent >= 100 ? -1 : geometry.radius)
    : -1;

  gsplat.setParameter("uSplatFilterRadius", radius);

  // Axes du pavé 3D.
  gsplat.setParameter("uSplatBoxX", [
    axes[0].x,
    axes[0].y,
    axes[0].z,
  ]);

  gsplat.setParameter("uSplatBoxY", [
    axes[1].x,
    axes[1].y,
    axes[1].z,
  ]);

  gsplat.setParameter("uSplatBoxZ", [
    axes[2].x,
    axes[2].y,
    axes[2].z,
  ]);

  gsplat.setParameter("uSplatBoxHalfSize", [
    halfSizes[0] ?? 0,
    halfSizes[1] ?? 0,
    halfSizes[2] ?? 0,
  ]);

  // Axes U/V et dimensions du pavé 2D.
  const axisU = mode === 2 ? axes[0] : splatFilterU;
  const axisV = mode === 2 ? axes[1] : splatFilterV;

  gsplat.setParameter("uSplatFilterU", [
    axisU.x,
    axisU.y,
    axisU.z,
  ]);

  gsplat.setParameter("uSplatFilterV", [
    axisV.x,
    axisV.y,
    axisV.z,
  ]);

  gsplat.setParameter("uSplatFilterHalfSize", [
    halfSizes[0] ?? 0,
    halfSizes[1] ?? 0,
  ]);

  gsplat.setWorkBufferModifier(SPLAT_OPACITY_MODIFIER);

  gsplat.workBufferUpdate = WORKBUFFER_UPDATE_ONCE;
}



function setSplatOpacity(value) {
  splatOpacity = value;
  for (const layer of splatLayers) applySplatOpacity(layer);
}

function setSplatPointsMode(on) {
  splatPointsMode = on;
  for (const layer of splatLayers) applySplatRenderMode(layer);
}

function applySplatPlacement(layer) {

  const { position, quaternion } = splatPlacement(layer.alignment ?? null, $("flipUp").checked);
  layer.entity.setLocalPosition(...position);
  layer.entity.setLocalRotation(...quaternion);
}

function applyUpFlip() {
  for (const layer of splatLayers) applySplatPlacement(layer);
}

async function removeSplatLayer(layer) {
  const index = splatLayers.indexOf(layer);
  if (index < 0) return;
  splatLayers.splice(index, 1);
  layer.unregister?.();
  layer.pointsResource?.material?.destroy?.();
  layer.pointsResource?.mesh?.destroy?.();
  layer.entity.destroy();
  layer.importer.dispose();
  cityLayer?.refreshNearSplats();

  if (!splatLayers.length) {
    releaseScene();
    return;
  }

  splatEntity = splatLayers[0].entity;
  centers = Float32Array.from(splatLayers.flatMap((item) => Array.from(item.centers)));
  sceneCount = splatLayers.reduce((total, item) => total + item.count, 0);
  sceneTools?.setSceneInfo({
    name: splatLayers.map((item) => item.name).join(", "),
    count: sceneCount,
  });
  collision.reset();
  computeSceneBounds();
  if (collisionIsEnabled()) await prepareCollision();
  refreshUI();
}

function releaseScene() {
  sceneReady = false;
  if (getPrincipalAxisName() === "custom") $("principalAxis").value = "z";
  $("customPrincipalAxis").disabled = true;
  updatePrincipalAxisHelp();
  sceneTools?.reset();
  colmapLayer?.clear();
  lidarLayer?.clear();
  gpkgLayer?.clear();
  cityLayer?.clear();
  gpsLayer?.clear();
  layerManager?.clear();

  pickSerial++;
  picking = false;

  navigation?.clearNavigation();
  measurement?.reset();
  collision?.reset();

  for (const layer of splatLayers.splice(0)) {
    layer.unregister?.();
    layer.entity.destroy();
    layer.importer.dispose();
  }
  splatEntity = null;

  centers = null;
  sceneCount = 0;
  sceneRadius = 1;
  sceneBox.makeEmpty();
  sceneCenter.set(0, 0, 0);
  collisionBlockedReason = "";

}

function canStartLoad() {
  return !!app && !disposed && !uiIsBlocked();
}

// Données sans splat (COLMAP, LiDAR) : la vue suit leur emprise.
function applyFreeBounds(box, bounds, frame) {
  const previousCenter = sceneCenter.clone();
  const previousTarget = target.clone();
  box.makeEmpty();
  if (bounds) {
    box.set(new THREE.Vector3(...bounds.min), new THREE.Vector3(...bounds.max));
  }
  if (!splatLayers.length) {
    navigation.clearNavigation();
    if (hasFreeData()) {
      computeSceneBounds();
      if (frame && bounds) {
        
        navigation.fitToView(sceneBox);
      } else {
        keepPivotOnCenter(previousCenter, previousTarget);
      }
    } else {
      sceneBox.makeEmpty();
      sceneCenter.set(0, 0, 0);
      sceneRadius = 1;
    }
  } else {
    computeSceneBounds();
  }
  refreshUI();
}

// Pivot resté sur l’ancien centre des données (ex. géoréférencement arrivé après l’import) :
// il suit le déplacement du centre, la caméra est décalée du même vecteur.
function keepPivotOnCenter(previousCenter, previousTarget) {
  const tolerance = 1e-6 * Math.max(1, sceneRadius);
  if (previousTarget.distanceTo(previousCenter) > tolerance) return;
  const delta = sceneCenter.clone().sub(previousCenter);
  if (delta.lengthSq() === 0) return;
  target.add(delta);
  camera.position.add(delta);
  syncCamera();
}

// Double-clic sur une couche : recadrage sur son emprise (vue 3D, orientation conservée),
// ou recentrage seul pour un splat, qui n'a pas d'emprise.
function focusOnLayer(focus) {
  if (!navigation) return;
  navigation.clearNavigation();
  if (focus.recenter) {
    navigation.recenterTarget(new THREE.Vector3(...focus.min));
    return;
  }
  navigation.fitToView(new THREE.Box3(
    new THREE.Vector3(...focus.min),
    new THREE.Vector3(...focus.max)
  ));
}

// Emprise d'un splat : extent de metadata.json (repère du splat, transformé par son entité) si présente,
// sinon centre moyen seul (recentrage).
function splatFocus(layer) {
  if (layer.extent) return splatExtentBox(layer);
  return splatCentroid(layer);
}

function splatExtentBox(layer) {
  const m = layer.entity.getWorldTransform().data;
  const { min, max } = layer.extent;
  const min3 = [Infinity, Infinity, Infinity];
  const max3 = [-Infinity, -Infinity, -Infinity];
  for (const x of [min[0], max[0]]) for (const y of [min[1], max[1]]) for (const z of [min[2], max[2]]) {
    const p = [
      m[0] * x + m[4] * y + m[8] * z + m[12],
      m[1] * x + m[5] * y + m[9] * z + m[13],
      m[2] * x + m[6] * y + m[10] * z + m[14],
    ];
    for (let axis = 0; axis < 3; axis++) {
      min3[axis] = Math.min(min3[axis], p[axis]);
      max3[axis] = Math.max(max3[axis], p[axis]);
    }
  }
  return { min: min3, max: max3, recenter: false };
}

// Centre moyen des centres d'un splat dans le repère de la vue.
function splatCentroid(layer) {
  const points = worldSplatCenters(layer);
  const count = points.length / 3;
  if (!count) return null;
  const center = [0, 0, 0];
  for (let i = 0; i < points.length; i += 3) {
    center[0] += points[i];
    center[1] += points[i + 1];
    center[2] += points[i + 2];
  }
  const mean = center.map((value) => value / count);
  return { min: mean, max: mean, recenter: true };
}

// Centres d'un splat dans le repère de la vue (même transformation que son entité).
function worldSplatCenters(layer) {
  const m = layer.entity.getWorldTransform().data;
  const src = layer.centers;
  const out = new Float32Array(src.length);
  for (let i = 0; i < src.length; i += 3) {
    const x = src[i], y = src[i + 1], z = src[i + 2];
    out[i] = m[0] * x + m[4] * y + m[8] * z + m[12];
    out[i + 1] = m[1] * x + m[5] * y + m[9] * z + m[13];
    out[i + 2] = m[2] * x + m[6] * y + m[10] * z + m[14];
  }
  return out;
}

function gatherSplatCoordinates(layers, keep = null) {
  const coordinates = [[], [], []];
  const point = new THREE.Vector3();

  for (const layer of layers) {
    const count = layer.centers.length / 3;
    const stride = Math.max(1, Math.ceil(count / 100_000));
    const matrix = new THREE.Matrix4().fromArray(
      layer.entity.getWorldTransform().data
    );
    for (let i = 0; i < count; i += stride) {
      point.set(
        layer.centers[i * 3],
        layer.centers[i * 3 + 1],
        layer.centers[i * 3 + 2]
      ).applyMatrix4(matrix);
      if (![point.x, point.y, point.z].every(Number.isFinite)) continue;
      if (keep && !keep(point)) continue;
      coordinates[0].push(point.x);
      coordinates[1].push(point.y);
      coordinates[2].push(point.z);
    }
  }
  return coordinates;
}

// Boîte au 1er/99e percentile pour ignorer les points isolés.
function percentileBox(coordinates, box) {
  const valid = coordinates[0].length;
  const sorted = coordinates.map((values) => values.sort((a, b) => a - b));

  const percentile = (values, q) =>
    values[Math.min(valid - 1, Math.floor(valid * q))];

  box.set(
    new THREE.Vector3(...sorted.map((values) => percentile(values, 0.01))),
    new THREE.Vector3(...sorted.map((values) => percentile(values, 0.99)))
  );

  const size = box.getSize(new THREE.Vector3());

  box.expandByScalar(
    Math.max(size.x, size.y, size.z, 1e-3) * 1e-3
  );
  return box;
}

// Centre du pivot de navigation : boîte des splats réellement affichés dans le frustum de la caméra.
function getVisibleSceneCenter() {
  camera.updateMatrixWorld(true);
  const frustum = new THREE.Frustum().setFromProjectionMatrix(
    new THREE.Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse)
  );
  const visible = splatLayers.filter((layer) => layer.entity.enabledInHierarchy);
  const coordinates = gatherSplatCoordinates(visible, (point) => frustum.containsPoint(point));
  if (!coordinates[0].length) return sceneCenter;
  return percentileBox(coordinates, new THREE.Box3()).getCenter(new THREE.Vector3());
}


// Estimation robuste du centre et de l'emprise des Gaussian Splats.
// L'ACP estime l'axe principal ; la boîte finale reste alignée sur XYZ.

function estimateSplatDistribution(coordinates, box) {
  const count = coordinates[0].length;

  box.makeEmpty();

  if (!count) return box;

  // Première estimation de l'emprise pour écarter les points extrêmes.
  const coarseCoordinates = coordinates.map((values) => [...values]);

  const coarseBox = percentileBox(
    coarseCoordinates,
    new THREE.Box3()
  );

  // Calcul du centre moyen sur les points conservés.
  const mean = [0, 0, 0];
  let validCount = 0;

  for (let i = 0; i < count; i++) {
    const x = coordinates[0][i];
    const y = coordinates[1][i];
    const z = coordinates[2][i];

    if (
      x < coarseBox.min.x || x > coarseBox.max.x ||
      y < coarseBox.min.y || y > coarseBox.max.y ||
      z < coarseBox.min.z || z > coarseBox.max.z
    ) continue;

    mean[0] += x;
    mean[1] += y;
    mean[2] += z;
    validCount++;
  }

  if (!validCount) return box;

  for (let i = 0; i < 3; i++) {
    mean[i] /= validCount;
  }

  // Matrice de covariance 3x3.
  const covariance = [
    [0, 0, 0],
    [0, 0, 0],
    [0, 0, 0],
  ];

  for (let i = 0; i < count; i++) {
    const x = coordinates[0][i];
    const y = coordinates[1][i];
    const z = coordinates[2][i];

    if (
      x < coarseBox.min.x || x > coarseBox.max.x ||
      y < coarseBox.min.y || y > coarseBox.max.y ||
      z < coarseBox.min.z || z > coarseBox.max.z
    ) continue;

    const d = [
      x - mean[0],
      y - mean[1],
      z - mean[2],
    ];

    for (let r = 0; r < 3; r++) {
      for (let c = 0; c < 3; c++) {
        covariance[r][c] += d[r] * d[c];
      }
    }
  }

  // Axe propre principal par itération de puissance.
  const largestDiagonal = covariance.map((row, i) => row[i]);
  const startAxis = largestDiagonal.indexOf(
    Math.max(...largestDiagonal)
  );

  let axis = [0, 0, 0];
  axis[startAxis] = 1;

  for (let iteration = 0; iteration < 32; iteration++) {
    const next = [
      covariance[0][0] * axis[0] + covariance[0][1] * axis[1] + covariance[0][2] * axis[2],
      covariance[1][0] * axis[0] + covariance[1][1] * axis[1] + covariance[1][2] * axis[2],
      covariance[2][0] * axis[0] + covariance[2][1] * axis[1] + covariance[2][2] * axis[2],
    ];

    const length = Math.hypot(...next);

    if (length < 1e-12) break;

    axis = next.map((value) => value / length);
  }

  // Centre robuste situé sur l'axe principal PCA.
  const projections = [];

  for (let i = 0; i < count; i++) {
    const point = [
      coordinates[0][i],
      coordinates[1][i],
      coordinates[2][i],
    ];

    if (
      point[0] < coarseBox.min.x || point[0] > coarseBox.max.x ||
      point[1] < coarseBox.min.y || point[1] > coarseBox.max.y ||
      point[2] < coarseBox.min.z || point[2] > coarseBox.max.z
    ) continue;

    projections.push(
      (point[0] - mean[0]) * axis[0] +
      (point[1] - mean[1]) * axis[1] +
      (point[2] - mean[2]) * axis[2]
    );
  }

  projections.sort((a, b) => a - b);

  const medianProjection =
    projections[Math.floor(projections.length / 2)];

  const center = new THREE.Vector3(
    mean[0] + axis[0] * medianProjection,
    mean[1] + axis[1] * medianProjection,
    mean[2] + axis[2] * medianProjection
  );

  splatFilterCenter.copy(center);
  splatFilterTranslation = 0;
  updateSplatTranslationControl();

  // Demi-dimensions robustes, calculées dans les axes du monde.
  const deviations = [[], [], []];

  for (let i = 0; i < count; i++) {
    const point = [
      coordinates[0][i],
      coordinates[1][i],
      coordinates[2][i],
    ];

    if (
      point[0] < coarseBox.min.x || point[0] > coarseBox.max.x ||
      point[1] < coarseBox.min.y || point[1] > coarseBox.max.y ||
      point[2] < coarseBox.min.z || point[2] > coarseBox.max.z
    ) continue;

    for (let axisIndex = 0; axisIndex < 3; axisIndex++) {
      deviations[axisIndex].push(
        Math.abs(point[axisIndex] - center.getComponent(axisIndex))
      );
    }
  }

  const halfSize = deviations.map((values) => {
    values.sort((a, b) => a - b);

    return Math.max(
      values[Math.min(
        values.length - 1,
        Math.floor(values.length * 0.99)
      )] * 1.1,
      1e-3
    );
  });

  box.set(
    new THREE.Vector3(
      center.x - halfSize[0],
      center.y - halfSize[1],
      center.z - halfSize[2]
    ),
    new THREE.Vector3(
      center.x + halfSize[0],
      center.y + halfSize[1],
      center.z + halfSize[2]
    )
  );

  // Initialisation de la référence du pavé 3D.
  splatRoi.references.box = {
    center: center.clone(),
    axes: [
      new THREE.Vector3(1, 0, 0),
      new THREE.Vector3(0, 1, 0),
      new THREE.Vector3(0, 0, 1),
    ],
    halfSizes: halfSize.slice(),
  };

  // Initialisation de la référence de la sphère.
  splatRoi.references.sphere = {
    center: center.clone(),
    radius: Math.hypot(
      halfSize[0],
      halfSize[1],
      halfSize[2]
    ),
  };

  return box;
}


// Recalcul du repère et des dimensions de la bbox2D.
// Z = axe principal sélectionné.
// X = profondeur du repère courant.
// Y = droite du repère courant.

function updateSplat2DDistribution(coordinates) {

  const count = coordinates[0].length;

  if (!count) return;

  // Repère identique à celui de navigation.js :
  // Z = axe principal sélectionné.
  const zAxis = getPrincipalAxis().clone().normalize();

  // X = droite de la caméra projetée dans le plan perpendiculaire à Z.
  const cameraRight = new THREE.Vector3(1, 0, 0)
    .applyQuaternion(camera.quaternion)
    .normalize();

  const xAxis = cameraRight.clone()
    .addScaledVector(zAxis, -cameraRight.dot(zAxis));

  if (xAxis.lengthSq() < 1e-12) return;

  xAxis.normalize();

  // Y complète le repère orthonormé direct.
  const yAxis = new THREE.Vector3()
    .crossVectors(zAxis, xAxis)
    .normalize();

  // Conserver le repère initial avant rotation.
  splatFilterBaseAxis.copy(zAxis);
  splatFilterBaseU.copy(xAxis);
  splatFilterBaseV.copy(yAxis);

  // Calculer les axes effectifs en appliquant la rotation.
  updateSplatRotationAxes();

  // Écarter les points extrêmes dans les axes du monde.
  const coarseCoordinates = coordinates.map((values) => [...values]);

  const coarseBox = percentileBox(
    coarseCoordinates,
    new THREE.Box3()
  );

  const projectionsU = [];
  const projectionsV = [];
  const projectionsZ = [];

  for (let i = 0; i < count; i++) {

    const point = new THREE.Vector3(
      coordinates[0][i],
      coordinates[1][i],
      coordinates[2][i]
    );

    if (
      point.x < coarseBox.min.x || point.x > coarseBox.max.x ||
      point.y < coarseBox.min.y || point.y > coarseBox.max.y ||
      point.z < coarseBox.min.z || point.z > coarseBox.max.z
    ) continue;

    const delta = point.sub(splatFilterCenter);

    projectionsU.push(Math.abs(delta.dot(xAxis)));
    projectionsV.push(Math.abs(delta.dot(yAxis)));
    projectionsZ.push(delta.dot(zAxis));
  }

  if (!projectionsU.length) return;

  const percentile = (values, fraction) => {

    values.sort((a, b) => a - b);

    return values[
      Math.min(
        values.length - 1,
        Math.floor(values.length * fraction)
      )
    ];
  };

  // Dimensions transversales de la bbox2D.
  splatFilterHalfSize.set(
    Math.max(percentile(projectionsU, 0.99) * 1.1, 1e-3),
    Math.max(percentile(projectionsV, 0.99) * 1.1, 1e-3)
  );

  // Étendue longitudinale suivant Z.
  // Elle sert uniquement à dessiner le volume de la bbox2D.
  splatFilterAxisMin = percentile(projectionsZ, 0.01);
  splatFilterAxisMax = percentile(projectionsZ, 0.99);

  // Mise à jour de la référence du pavé 2D.
  // Ne modifie pas le mode actif.
  splatRoi.references.box2d = {
    center: splatFilterCenter.clone(),
    axis: zAxis.clone(),
    u: xAxis.clone(),
    v: yAxis.clone(),
    halfSizes: [
      splatFilterHalfSize.x,
      splatFilterHalfSize.y,
    ],
    longitudinalMin: splatFilterAxisMin,
    longitudinalMax: splatFilterAxisMax,
  };
}

// Cadrage de la scène : union de tous les calques (splats, emprises métadonnées, COLMAP, LiDAR, données filaires, CityJSON).
function computeSceneBounds() {
  const debug = true;

  const logBox = (name, box) => {
    if (!debug) return;
    console.log(`[SCENE BOUNDS] ${name}`, {
      min: box.min.toArray(),
      max: box.max.toArray(),
      center: box.getCenter(new THREE.Vector3()).toArray(),
      size: box.getSize(new THREE.Vector3()).toArray(),
      empty: box.isEmpty(),
    });
  };

  const splatCoordinates = gatherSplatCoordinates(splatLayers);

  if (debug) {
    console.log("[SCENE BOUNDS] Splat coordinates", {
      count: splatCoordinates[0].length,
      layers: splatLayers.length,
    });
  }

  // Emprise générale des GS.
  estimateSplatDistribution(splatCoordinates, splatBox);
  logBox("splatBox", splatBox);

  // Repère et dimensions de la bbox2D selon l'axe principal sélectionné.
  updateSplat2DDistribution(splatCoordinates);
  updateSplatBounds();

  // BBox générale de la scène : comportement existant conservé.
  sceneBox.makeEmpty();

  if (!splatBox.isEmpty()) {
    sceneBox.copy(splatBox);
  }
  logBox("sceneBox après splatBox", sceneBox);

  for (const [index, layer] of splatLayers.entries()) {
    if (!layer.extent) {
      if (debug) {
        console.log(`[SCENE BOUNDS] Splat layer ${index}: pas d'extent`);
      }
      continue;
    }

    const { min, max } = splatExtentBox(layer);
    const extentBox = new THREE.Box3(
      new THREE.Vector3(...min),
      new THREE.Vector3(...max)
    );

    logBox(`splat layer ${index} extent`, extentBox);

    sceneBox.union(extentBox);
    logBox(`sceneBox après splat layer ${index} extent`, sceneBox);
  }

  for (const [name, box] of [
    ["colmapBox", colmapBox],
    ["lidarBox", lidarBox],
    ["wireBox", wireBox],
  ]) {
    logBox(name, box);

    if (!box.isEmpty()) {
      sceneBox.union(box);
      logBox(`sceneBox après ${name}`, sceneBox);
    }
  }

  if (sceneBox.isEmpty()) {
    sceneBox.set(
      new THREE.Vector3(-1, -1, -1),
      new THREE.Vector3(1, 1, 1)
    );
    logBox("sceneBox fallback", sceneBox);
  }

  sceneBox.getCenter(sceneCenter);
  sceneRadius = Math.max(
    sceneBox.getBoundingSphere(new THREE.Sphere()).radius,
    1e-3
  );

  if (debug) {
    console.log("[SCENE BOUNDS] Final", {
      sceneCenter: sceneCenter.toArray(),
      sceneRadius,
    });
  }

  updateSplatRadiusValue();

  for (const layer of splatLayers) {
    applySplatOpacity(layer);
  }
}

async function loadSceneInternal(source, name, { append = false } = {}) {
  if (!canStartLoad()) return false;

  const hadLayers = hasAnyLayer();

  if (!isSupportedSceneName(name)) {
    setStatus("Formats acceptés : .sog, .ply, .splat ou .ksplat.", true);
    return false;
  }

  isLoading = true;

  if (!append) navigation.clearNavigation();

  gifRecorder.cancel(sceneReady);

  const startedAt = performance.now();
  let newLayer = null;

  const sceneImporter = createSceneImporter({
    app,
    setStatus,
    onProgress(message, fraction, detail) {
      if (!disposed) progress.update(message, fraction, detail);
    },
  });

  try {
    if (!append) releaseScene();

    refreshUI();
    loadingStep(`Préparation de ${name}…`);
    await sleep(0);

    const asset = await sceneImporter.load(source, name);

    if (disposed) {
      sceneImporter.dispose();
      return false;
    }

    const resource = asset.resource;

    if (!resource) {
      throw new Error("PlayCanvas n’a pas créé la ressource GSplat.");
    }

    const layerCenters = resource.centers;

    if (!layerCenters?.length || layerCenters.length % 3 !== 0) {
      throw new Error("Centres des splats indisponibles pour le cadrage.");
    }

    const count = Math.max(
      layerCenters.length / 3,
      Number(resource.numSplats) || 0
    );

    const entity = new pc.Entity(name);
    entity.addComponent("gsplat", { asset, unified: true });
    app.root.addChild(entity);

    newLayer = {
      name,
      count,
      centers: layerCenters,
      gsplatData: resource.gsplatData,
      entity,
      importer: sceneImporter,
      colors: splatColors(resource.gsplatData),
    };

    applySplatPlacement(newLayer);
    applySplatRenderMode(newLayer);
    applySplatOpacity(newLayer);

    newLayer.unregister = layerManager?.add({
      id: `splat-${nextSplatLayerId++}`,
      name: `${name} (${count.toLocaleString("fr-FR")} splats)`,
      setVisible(visible) { entity.enabled = visible; },
      onRemove: () => removeSplatLayer(newLayer),
      getFocus: () => splatFocus(newLayer),
    });

    splatLayers.push(newLayer);
    cityLayer?.refreshNearSplats();
    splatEntity ??= entity;

    centers = new Float32Array(splatLayers.reduce(
      (total, layer) => total + layer.centers.length, 0
    ));

    let offset = 0;
    for (const layer of splatLayers) {
      centers.set(layer.centers, offset);
      offset += layer.centers.length;
    }

    sceneCount = splatLayers.reduce((total, layer) => total + layer.count, 0);

    sceneTools?.setSceneInfo({
      name: splatLayers.map((layer) => layer.name).join(", "),
      count: sceneCount,
    });

    enforceCollisionBudget();
    refreshUI();

    if (!append) {
      camera.position.set(0, 0, 5);
      camera.up.set(0, 1, 0);
      target.set(0, 0, 0);
    }

    loadingStep("Calcul du cadrage…");
    await sleep(0);

    if (disposed) return false;

    computeSceneBounds();

    const fitSize = new THREE.Vector3();
    const fitCenter = new THREE.Vector3();

    sceneBox.getSize(fitSize);
    sceneBox.getCenter(fitCenter);

    console.log("[FIT SCENEBOX]", {
      min: sceneBox.min.toArray(),
      max: sceneBox.max.toArray(),
      size: fitSize.toArray(),
      center: fitCenter.toArray(),
      radius: sceneBox.getBoundingSphere(new THREE.Sphere()).radius,
    });

    if (!hadLayers) navigation.fitToView(sceneBox);

    console.log("[INITIAL CAMERA DEBUG]", {
      append,
      hadLayers,
      pendingCamera,
      pendingUp,
      cameraPosition: camera.position.toArray(),
      cameraUp: camera.up.toArray(),
      target: target.toArray(),
    });

    let cameraError = null;

    if (hadLayers && !append && pendingCamera !== null) {
      try {
        applyCameraString(pendingCamera, pendingUp);
      } catch (error) {
        cameraError = error.message;
      }

      pendingCamera = null;
      pendingUp = null;
    }

    if (!hadLayers && !append) {
      pendingCamera = null;
      pendingUp = null;
    }

    syncCamera();

    loadingStep("Premier rendu…");
    await nextRenderedFrame();

    if (disposed) return false;

    memoryWatchdog?.check("après premier rendu");

    if (append) collision.reset();

    if (!append || collisionIsEnabled()) await prepareCollision();

    if (disposed) return false;

    sceneReady = true;

    const size = sceneBox.getSize(new THREE.Vector3());
    const elapsed = ((performance.now() - startedAt) / 1000).toFixed(1);

    let info =
      `Scène chargée · ${elapsed} s · PlayCanvas\n` +
      `Dimensions : ${size.x.toFixed(1)} × ` +
      `${size.y.toFixed(1)} × ${size.z.toFixed(1)}`;

    if (collisionBlockedReason) {
      info += "\nAnticollision désactivée : protection mémoire.";
    }

    if (cameraError) info += `\n${cameraError}`;

    setStatus(
      info,
      cameraError ? "error" : collisionBlockedReason ? "warning" : "success"
    );

    return true;

  } catch (error) {
    if (disposed) return false;

    console.error("Chargement :", error);

    if (append && newLayer) {
      newLayer.unregister?.();
      newLayer.entity.destroy();
      newLayer.importer.dispose();

      const index = splatLayers.indexOf(newLayer);
      if (index >= 0) splatLayers.splice(index, 1);

      splatEntity = splatLayers[0]?.entity ?? null;

      centers = splatLayers.length
        ? Float32Array.from(splatLayers.flatMap((layer) => Array.from(layer.centers)))
        : null;

      sceneCount = splatLayers.reduce((total, layer) => total + layer.count, 0);

      collision.reset();

      if (splatLayers.length) {
        computeSceneBounds();

        sceneTools?.setSceneInfo({
          name: splatLayers.map((layer) => layer.name).join(", "),
          count: sceneCount,
        });

        sceneReady = true;

        if (collisionIsEnabled()) await prepareCollision();

      } else if (hasAnyLayer()) {
        sceneImporter.dispose();

      } else {
        sceneImporter.dispose();
        releaseScene();
      }

    } else if (append) {
      sceneImporter.dispose();

    } else {
      sceneImporter.dispose();
      releaseScene();
    }

    setStatus(`Erreur : ${error?.message || error}`, true);
    return false;

  } finally {
    isLoading = false;

    if (!disposed) {
      progress.hide();
      refreshUI();
    }
  }
}


async function resetAndLoad(source, name) {
  if (!canStartLoad()) return;

  loadedFileSource = null;
  loadedFileName = null;
  loadedFileIsLocal = false;

  const loaded = await loadSceneInternal(source, name);

  if (!loaded || disposed) return;

  loadedFileName = name;

  if (source instanceof Blob) {
    loadedFileIsLocal = true;
  } else {
    const url = new URL(source, location.href);

    if (["http:", "https:"].includes(url.protocol)) {
      loadedFileSource = source;
    } else {
      loadedFileIsLocal = true;
    }
  }

  rememberCamera();
  return true;
}

async function loadFile(file) {
  if (!file) return;
  if (!canStartLoad()) {
    setStatus("Impossible d’ouvrir un fichier pendant le chargement ou l’export.", true);
    return;
  }

  if (!isSupportedSceneName(file.name)) {
    setStatus("Formats acceptés : .sog, .ply, .splat ou .ksplat.", true);
    return;
  }

  await resetAndLoad(file, file.name);
}

// Un métadonnées sans output_reference (pas de géoréférencement) ne doit pas provoquer d'erreur.
async function hasOutputReference(file) {
  return "output_reference" in JSON.parse(await file.text());
}

async function appendScene(source, name) {
  const loaded = !sceneReady && !hasAnyLayer()
    ? await resetAndLoad(source, name)
    : await loadSceneInternal(source, name, { append: true });
  return loaded ? splatLayers.at(-1) : null;
}

async function appendSceneWithGeoref(file, georefFile) {
  const hasReference = georefFile && (
    !/metadata\.json$/i.test(georefFile.name) || await hasOutputReference(georefFile)
  );
  if (!hasReference && sceneTools?.getGeoref?.()) {
    throw new Error(`Le splat ${file.name} n’a pas de métadonnées géoréférencées.`);
  }
  const layer = await appendScene(file.blob ?? file, file.name);
  if (!layer) throw new Error(`Le splat ${file.name} n’a pas été chargé : réessaie.`);
  if (hasReference) {
    try {
      layer.alignment = await sceneTools.attachSplatReference(georefFile);
      if (/metadata\.json$/i.test(georefFile.name)) {
        layer.extent = JSON.parse(await georefFile.text()).extent ?? null;
      }
      applySplatPlacement(layer);
    } catch (error) {
      await removeSplatLayer(layer);
      throw error;
    }
  }
}

// Une donnée géoréférencée ne peut pas se poser dans une vue sans repère : le splat déjà
// posé (sans métadonnées) resterait à l’identité, donc décalé.
function assertGeoreferencedAllowed() {
  if (!sceneTools?.getGeoref?.() && splatLayers.length) {
    throw new Error(
      "La vue n’est pas géoréférencée : ajoute d’abord le splat avec ses métadonnées, ou recharge la scène."
    );
  }
}

async function handleDroppedFiles(fileList, items) {
  if ((!fileList?.length && !items?.length) || !canStartLoad()) return;

  try {
    const { files, hasDirectory } = await collectDroppedFiles(items, fileList);
    if (!files.length) throw new Error("Le dossier déposé ne contient aucun fichier.");

    if (files.every((f) => isImageFileName(f.name))) {
      if (!colmapLayer) throw new Error("L’importeur COLMAP n’est pas initialisé.");
      await colmapLayer.setImageFiles(files);
      return;
    }

    const lidarFile = files.find((f) => /\.(laz|las)$/i.test(f.name));
    if (lidarFile) {
      const sidecarName = `${lidarFile.name}.json`.toLowerCase();
      const sidecar = files.find((f) => f.name.toLowerCase() === sidecarName) ?? null;
      if (files.length === (sidecar ? 2 : 1)) {
        if (!lidarLayer) throw new Error("L’importeur LiDAR n’est pas initialisé.");
        assertGeoreferencedAllowed();
        await lidarLayer.loadFile(lidarFile, sidecar);
        return;
      }
    }

    const gpkgFile = files.find((f) => /\.(gpkg|geojson)$/i.test(f.name));
    if (gpkgFile && files.length === 1) {
      if (!gpkgLayer) throw new Error("L’importeur de données filaires n’est pas initialisé.");

      // Un GeoJSON géoréférencé peut définir le repère de la vue.
      // Le contrôle existant est conservé pour les GeoPackage.
      if (/\.gpkg$/i.test(gpkgFile.name)) {
        assertGeoreferencedAllowed();
      }

      await gpkgLayer.loadFile(gpkgFile);
      return;
    }

    const sceneFiles = files.filter((f) => isSupportedSceneName(f.name));
    const sceneFile = sceneFiles[0];
    const directoryType = hasDirectory ? directoryImportType(files, sceneFiles) : null;
    if (sceneFile && files.length === 2) {
      const georefFile = findSceneGeorefFile(sceneFile, files);
      if (georefFile) {
        await appendSceneWithGeoref(sceneFile, georefFile);
        return;
      }
    }

    if (directoryType === "scenes") {
      const fit = !hasAnyLayer();
      for (const file of sceneFiles) {
        await appendSceneWithGeoref(file, findSceneGeorefFile(file, files));
      }
      computeSceneBounds();
      if (fit) navigation.fitToView(sceneBox);
      syncCamera();
      collision.reset();
      if (collisionIsEnabled()) await prepareCollision();
      return;
    }

    if (directoryType === "colmap" || (!hasDirectory && hasColmapModel(files))) {
      if (!colmapLayer) throw new Error("L’importeur COLMAP n’est pas initialisé.");
      await colmapLayer.loadFromFileList(files);
      if (files.some((f) => isImageFileName(f.name))) await colmapLayer.setImageFiles(files);
      return;
    }

    if (files.length !== 1) {
      if (hasDirectory) {
        throw new Error(
          "Aucun splat ni triplet COLMAP cameras.bin, images.bin, points3D.bin trouvé dans le dossier déposé."
        );
      }
      throw new Error(
        "Dépose un fichier à la fois : scène, JSON, puis GPX."
      );
    }

    const file = files[0];

    if (/\.(laz|las)\.json$/i.test(file.name)) {
      throw new Error(
        "Ce JSON est le fichier d’accompagnement du LiDAR : dépose-le avec le .laz correspondant."
      );
    }

    if (/\.json$/i.test(file.name)) {
      const text = await file.text();
      if (isCityJsonText(text)) {
        if (!cityLayer) throw new Error("L’importeur CityJSON n’est pas initialisé.");
        assertGeoreferencedAllowed();
        await cityLayer.loadText(text, file.name);
        return;
      }
    }

    if (/\.(json|gpx)$/i.test(file.name)) {
      await sceneTools.importFile(file);
    } else if (isSupportedSceneName(file.name)) {
      if (sceneTools?.getGeoref?.()) {
        throw new Error(
          "La scène est déjà géoréférencée : ajoute le splat avec son gauge.txt ou son georef_stats.json."
        );
      }
      await appendScene(file, file.name);
    } else {
      await loadFile(file);
    }
  } catch (error) {
    if (disposed) return;

    console.error("Import :", error);
    setStatus(`Import impossible : ${error?.message || error}`, true);
  }
}

function pickImageAtPixel(clientX, clientY) {
  if (!canvas || !cameraEntity) return;
  if (!colmapLayer) return;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  camera.updateMatrixWorld();
  const ndc = new THREE.Vector2(
    ((clientX - rect.left) / rect.width) * 2 - 1,
    -((clientY - rect.top) / rect.height) * 2 + 1
  );
  const raycaster = new THREE.Raycaster();
  raycaster.setFromCamera(ndc, camera);
  colmapLayer.pickImageRay(raycaster.ray.origin.toArray(), raycaster.ray.direction.toArray());
}

async function selectPivotAtPixel(clientX, clientY) {
  if (!sceneReady || disposed || !cameraEntity) return false;
  const serial = ++pivotSerial;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return false;
  const px = clientX - rect.left;
  const py = clientY - rect.top;

  let pivot = null;
  if (splatLayers.length) {
    try {
      await nextRenderedFrame();
      if (disposed || serial !== pivotSerial) return false;
      picker.resize(Math.max(1, canvas.width), Math.max(1, canvas.height));
      const layer = app.scene.layers.getLayerByName("World");
      picker.prepare(cameraEntity.camera, app.scene, [layer]);
      const hit = await picker.getWorldPointAsync(
        Math.floor((px * canvas.width) / rect.width),
        Math.floor((py * canvas.height) / rect.height)
      );
      if (disposed || serial !== pivotSerial) return false;
      if (hit && Number.isFinite(hit.x) && Number.isFinite(hit.y) && Number.isFinite(hit.z)) {
        pivot = { point: [hit.x, hit.y, hit.z], label: "splat" };
      }
    } catch (error) {
      console.error("Picking :", error);
    }
  }

  if (!pivot) {
    const sources = collectPivotSources();
    if (sources.length) {
      pivot = findPivotAtPixel({
        sources,
        camera: {
          matrix: cameraEntity.getWorldTransform().data,
          fov: cameraEntity.camera.fov,
          horizontalFov: cameraEntity.camera.horizontalFov,
        },
        px,
        py,
        width: rect.width,
        height: rect.height,
      });
    }
  }

  if (!pivot) {
    setStatus("Aucune donnée sous le clic : pivot conservé.");
    return false;
  }

  const [x, y, z] = pivot.point;
  const next = new THREE.Vector3(x, y, z);
  if (next.distanceToSquared(camera.position) < 1e-12) return false;
  target.copy(next);
  syncCamera();
  requestGifCapture();
  setStatus(`Pivot sur ${pivot.label} · axe ${getPrincipalAxisLabel()}.`);
  return true;
}

const FEATURE_HOVER_DELAY_MS = 500;
const FEATURE_HOVER_RADIUS_PX = 8;

// Attributs affichés après un survol immobile de FEATURE_HOVER_DELAY_MS sur un point vectoriel.
const featurePanel = createFeaturePanel(container);
let featureTimer = null;
let featureEvent = null;

function hideFeaturePanel() {
  clearTimeout(featureTimer);
  featureTimer = null;
  featurePanel.hide();
}

canvas.addEventListener("pointermove", (event) => {
  hideFeaturePanel();
  if (event.buttons) return;
  featureEvent = { clientX: event.clientX, clientY: event.clientY };
  featureTimer = setTimeout(() => {
    featureTimer = null;
    if (!cameraEntity) return;
    const rect = canvas.getBoundingClientRect();
    const px = featureEvent.clientX - rect.left;
    const py = featureEvent.clientY - rect.top;
    const hit = findVertexAtPixel({
      sources: collectPivotSources().filter((source) => source.attributes),
      camera: {
        matrix: cameraEntity.getWorldTransform().data,
        fov: cameraEntity.camera.fov,
        horizontalFov: cameraEntity.camera.horizontalFov,
      },
      px,
      py,
      width: rect.width,
      height: rect.height,
      radiusPx: FEATURE_HOVER_RADIUS_PX,
    });
    if (!hit?.attributes) return;
    const containerRect = container.getBoundingClientRect();
    featurePanel.show(hit.attributes, featureEvent.clientX - containerRect.left, featureEvent.clientY - containerRect.top);
  }, FEATURE_HOVER_DELAY_MS);
});
canvas.addEventListener("pointerleave", hideFeaturePanel);

// Le sparse COLMAP géoréférencé est en ENU ; sa pose dans le repère de la vue suit la même transformation que le LAZ.
let colmapPlacementView = undefined;
let colmapPlacement = null;
function currentColmapPlacement() {
  const view = sceneTools?.getGeoref() ?? null;
  if (view !== colmapPlacementView) {
    colmapPlacementView = view;
    colmapPlacement = view?.originGeographic
      ? layerPlacement(view, createEnuFrame(view.epsg, view.originGeographic))
      : null;
  }
  return colmapPlacement;
}

// Profondeur du point le plus éloigné dans l'axe de vue, tous calques confondus (splats, COLMAP, LiDAR,
// GeoPackage, CityJSON, trace GPS). Sans point dans le disque central, la recherche couvre tout l'écran ;
// retourne null si aucun point n'est visible.
function getViewAxisDepth() {
  if (!canvas || !cameraEntity) return null;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  camera.updateMatrixWorld(true);
  const sources = [
    ...splatLayers
      .filter((layer) => layer.entity.enabledInHierarchy)
      .map((layer) => ({
        positions: layer.centers,
        matrix: layer.entity.getWorldTransform().data,
      })),
    ...collectPivotSources(),
  ];
  const track = sceneTools?.getGpsTrack?.();
  if (track?.pointsWorld?.length) {
    sources.push({
      positions: Float32Array.from(track.pointsWorld.flatMap((p) => [p.x, p.y, p.z])),
      matrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    });
  }
  const viewCamera = {
    matrix: camera.matrixWorld.elements,
    fov: camera.fov,
    horizontalFov: false,
  };
  const size = { width: rect.width, height: rect.height };
  return findFarthestAxisDepth({ sources, camera: viewCamera, ...size }) ??
    findFarthestAxisDepth({ sources, camera: viewCamera, ...size, radiusRatio: Infinity });
}

function collectPivotSources() {
  const layers = [lidarLayer, colmapLayer, gpkgLayer, cityLayer];
  return layers.flatMap((layer) =>
    (layer?.getPivotSources?.() ?? []).map((source) => ({
      label: source.label,
      positions: source.positions,
      matrix: source.entity.getWorldTransform().data,
      attributes: source.attributes,
    }))
  );
}

// Zoom sur un rectangle : recadre la caméra (orientation conservée) pour que les points 3D
// retenus (splats, COLMAP, LiDAR, GPKG, CityJSON) remplissent la vue. isInside(point) teste le rectangle.
function fitViewToPointsInside(isInside) {
  camera.updateMatrixWorld(true);
  const coordinates = [[], [], []];
  const point = new THREE.Vector3();
  const sources = [
    ...splatLayers.map((layer) => ({
      positions: layer.centers,
      matrix: layer.entity.getWorldTransform().data,
    })),
    ...collectPivotSources(),
  ];
  for (const source of sources) {
    const m = new THREE.Matrix4().fromArray(source.matrix);
    const count = source.positions.length / 3;
    for (let i = 0; i < count; i++) {
      point.set(
        source.positions[i * 3],
        source.positions[i * 3 + 1],
        source.positions[i * 3 + 2]
      ).applyMatrix4(m);
      if (!Number.isFinite(point.x + point.y + point.z) || !isInside(point)) continue;
      coordinates[0].push(point.x);
      coordinates[1].push(point.y);
      coordinates[2].push(point.z);
    }
  }
  if (!coordinates[0].length) return false;

  // percentileBox trie les tableaux : on lui passe des copies pour garder les triplets alignés.
  const center = percentileBox(coordinates.map((values) => values.slice()), new THREE.Box3())
    .getCenter(new THREE.Vector3());
  const q = camera.quaternion;
  const forward = new THREE.Vector3(0, 0, -1).applyQuaternion(q);
  const distance = fitDistanceToPoints(
    coordinates,
    center,
    {
      forward,
      right: new THREE.Vector3(1, 0, 0).applyQuaternion(q),
      up: new THREE.Vector3(0, 1, 0).applyQuaternion(q),
    },
    {
      fovDeg: camera.fov,
      aspect: camera.aspect,
      zoom: camera.zoom,
      minDistance: Math.max(sceneRadius, 1e-3) * 1e-4,
    }
  );
  if (!distance) return false;
  target.copy(center);
  camera.position.copy(center).addScaledVector(forward, -distance);
  syncCamera();
  return true;
}

async function selectPointInView(key, button) {
  // Sans splat, rien n'est pickable : le pivot est le centre des données COLMAP.
  if (!splatLayers.length) {
    if (sceneBox.isEmpty()) return false;
    target.copy(sceneCenter);
    if (target.distanceToSquared(camera.position) < 1e-12) {
      target.copy(camera.position).addScaledVector(
        camera.getWorldDirection(new THREE.Vector3()),
        Math.max(sceneRadius, 1e-3)
      );
    }
    syncCamera();
    requestGifCapture();
    setStatus(`Pivot au centre des données COLMAP · axe ${getPrincipalAxisLabel()}.`);
    return true;
  }

  const serial = ++pickSerial;
  picking = true;

  const stillValid = () =>
    !disposed &&
    serial === pickSerial &&
    navigation.heldButtons.get(key) === button &&
    sceneReady;

  try {
    setStatus("Sélection du point visé au centre…");
    await nextRenderedFrame();

    if (!stillValid()) return false;

    picker.resize(
      Math.max(1, canvas.width),
      Math.max(1, canvas.height)
    );

    const layer = app.scene.layers.getLayerByName("World");
    picker.prepare(cameraEntity.camera, app.scene, [layer]);

    const point = await picker.getWorldPointAsync(
      Math.floor(picker.width / 2),
      Math.floor(picker.height / 2)
    );

    if (!stillValid()) return false;

    const selected = point
      ? new THREE.Vector3(point.x, point.y, point.z)
      : null;

    const valid =
      selected !== null &&
      selected.toArray().every(Number.isFinite) &&
      selected.distanceToSquared(camera.position) >= 1e-12;

    if (valid) {
      target.copy(selected);
    } else if (
      !target.toArray().every(Number.isFinite) ||
      target.distanceToSquared(camera.position) < 1e-12
    ) {
      target.copy(camera.position).addScaledVector(
        camera.getWorldDirection(new THREE.Vector3()),
        Math.max(sceneRadius, 1e-3)
      );
    }

    syncCamera();
    requestGifCapture();

    const axis = getPrincipalAxisLabel();

    setStatus(
      valid
        ? `Rotation autour du splat visé · axe ${axis}.`
        : `Aucun splat visé : pivot de visée conservé · axe ${axis}.`
    );

    return true;
  } catch (error) {
    if (!disposed && serial === pickSerial) {
      console.error("Picking :", error);
      setStatus(`Sélection impossible : ${error?.message || error}`, true);
    }

    return false;
  } finally {
    if (serial === pickSerial) picking = false;
  }
}

// Repère caméra PlayCanvas (regarde vers -Z) : { local, tanV } ou null si pas de caméra.
function cameraLocal(point) {
  if (!cameraEntity?.camera) return null;
  const local = cameraEntity
    .getWorldTransform()
    .clone()
    .invert()
    .transformPoint(new pc.Vec3(point.x, point.y, point.z), new pc.Vec3());
  const cam = cameraEntity.camera;
  const aspect = canvas.clientWidth / canvas.clientHeight;
  const halfFov = (cam.fov * Math.PI) / 360;
  // fov horizontal si horizontalFov, sinon vertical (convention PlayCanvas).
  const tanV = cam.horizontalFov ? Math.tan(halfFov) / aspect : Math.tan(halfFov);
  return { local, tanV, aspect };
}

// Projection perspective manuelle (pixels CSS), vérifiée contre Mat4.setPerspective.
function projectToScreen(point, out) {
  const info = cameraLocal(point);
  if (!info || info.local.z >= -1e-6) return false;
  const { local, tanV, aspect } = info;
  const depth = -local.z * tanV;
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  out.set(
    (((local.x / (depth * aspect)) * 0.5) + 0.5) * width,
    (0.5 - (local.y / depth) * 0.5) * height,
    -local.z
  );
  return true;
}

// Pixels écran par unité de monde à ce point (0 si derrière la caméra).
function pixelScaleAt(point) {
  const info = cameraLocal(point);
  if (!info || info.local.z >= -1e-6) return 0;
  return canvas.clientHeight / (2 * info.tanV * -info.local.z);
}

function parseNumbers(value, count) {
  const parts = value.split(",").map((part) => part.trim());
  const numbers = parts.map(Number);

  if (
    parts.length !== count ||
    parts.some((part) => part === "") ||
    !numbers.every(Number.isFinite)
  ) {
    throw new Error(
      `Fournir ${count} nombres séparés par des virgules.`
    );
  }

  return numbers;
}

function serialize(values) {
  return values.map((value) =>
    Number(value.toPrecision(12))
  ).join(",");
}

function getCameraString() {
  const up = new THREE.Vector3(0, 1, 0)
    .applyQuaternion(camera.quaternion)
    .normalize();

  return serialize([
    ...camera.position.toArray(),
    ...target.toArray(),
    ...up.toArray(),
  ]);
}

function applyCameraString(value, upValue = null) {
  const count = value.split(",").length;

  if (count !== 6 && count !== 9) {
    throw new Error("Caméra invalide : fournir 6 ou 9 nombres.");
  }

  const values = parseNumbers(value, count);
  const position = new THREE.Vector3(...values.slice(0, 3));
  const newTarget = new THREE.Vector3(...values.slice(3, 6));

  const up = count === 9
    ? new THREE.Vector3(...values.slice(6, 9))
    : upValue
      ? new THREE.Vector3(...parseNumbers(upValue, 3))
      : new THREE.Vector3(0, 1, 0);

  const direction = newTarget.clone().sub(position);

  if (direction.lengthSq() < 1e-12) {
    throw new Error("La position et la cible doivent être différentes.");
  }

  if (up.lengthSq() < 1e-12) {
    throw new Error("Le vecteur vertical ne doit pas être nul.");
  }

  direction.normalize();
  up.normalize().addScaledVector(direction, -up.dot(direction));

  if (up.lengthSq() < 1e-12) {
    if (count === 9 || upValue) {
      throw new Error("Le vecteur vertical est parallèle à la visée.");
    }

    up.set(0, 0, 1);
    if (Math.abs(up.dot(direction)) > 0.999) up.set(1, 0, 0);
    up.addScaledVector(direction, -up.dot(direction));
  }

  camera.position.copy(position);
  camera.up.copy(up.normalize());
  target.copy(newTarget);

  syncCamera();
  $("cameraValue").value = getCameraString();
}

function buildViewUrl() {
  const url = new URL(location.href);

  for (const key of ["file", "camera_up", "camera_pos", "flipUp"]) {
    url.searchParams.delete(key);
  }

  if (!loadedFileIsLocal && loadedFileSource) {
    url.searchParams.set("file", loadedFileSource);
  }

  url.searchParams.set("flipUp", $("flipUp").checked ? "1" : "0");
  url.searchParams.set("camera_pos", getCameraString());

  return url;
}

function rememberCamera() {
  const url = buildViewUrl();

  try {
    history.replaceState(null, "", url.href);
  } catch (error) {
    console.warn("Mise à jour de l’URL :", error);
  }

  return url.href;
}

async function exportCamera() {
  if (!canNavigate()) return;

  navigation.clearNavigation();

  const cameraString = getCameraString();
  $("cameraValue").value = cameraString;
  $("cameraSection").open = true;

  rememberCamera();

  const viewUrl =
    !loadedFileIsLocal && loadedFileSource
      ? buildViewUrl().href
      : null;

  try {
    await navigator.clipboard.writeText(viewUrl || cameraString);

    setStatus(
      viewUrl
        ? `URL complète copiée · ${loadedFileName}.`
        : "Fichier local : coordonnées caméra copiées."
    );
  } catch {
    if (viewUrl) {
      window.prompt("Copie cette URL :", viewUrl);
      setStatus("URL présentée pour copie manuelle.");
    } else {
      $("cameraValue").focus();
      $("cameraValue").select();
      setStatus("Copie les coordonnées avec Ctrl/Cmd+C.");
    }
  }
}

async function exportSplatFile() {
  if (!splatLayers.length) {
    setStatus("Aucun splat à exporter.");
    return;
  }

  try {
    const count = await exportSplat({
      layers: splatLayers,
      roi: splatRoi.geometry,
      roiType: splatRoi.type,
      radiusPercent: splatRadiusPercent,
      verticalAxis: getSavedVerticalAxis(),
    });

    setStatus(
      `Export terminé : ${count.toLocaleString("fr-FR")} splats.`
    );
  } catch (error) {
    console.error("[EXPORT SPLAT]", error);
    setStatus(`Erreur d'export : ${error.message}`);
  }
}

function fitImageDistance(imageWidth, imageHeight, horizontalFov, aspect, margin = 1.1) {
    const fovH = horizontalFov;
    const fovV = 2 * Math.atan(Math.tan(fovH / 2) / aspect);

    const distanceH = imageWidth / (2 * Math.tan(fovH / 2));
    const distanceV = imageHeight / (2 * Math.tan(fovV / 2));

    return Math.max(distanceH, distanceV) * margin;
}



function goToImageView() {
  if (!canNavigate()) return;

  const pose = colmapLayer?.getShownImagePose();

  if (!pose) {
    setStatus("Aucune image COLMAP affichée.", true);
    return;
  }

  navigation.clearNavigation();

  // L'axe vertical reste celui de l'application.
  const axis = getPrincipalAxis();

  applyCameraString([
    ...pose.position,
    ...pose.target,
    axis.x,
    axis.y,
    axis.z
  ].join(","));

  if (
    Number.isFinite(pose.horizontalFov) &&
    Number.isFinite(pose.verticalFov) &&
    pose.horizontalFov > 0 &&
    pose.verticalFov > 0
  ) {
    const rect = canvas.getBoundingClientRect();
    const aspect = camera.aspect;

    // Repère propre à l'image COLMAP.
    const add = (a, b) => a.map((v, i) => v + b[i]);
    const scale = (v, s) => v.map(x => x * s);

    const position = pose.position;
    const target = pose.target;
    const forward = pose.forward;
    const imageRight = pose.imageRight;
    const imageUp = pose.imageUp;

    const distance = Math.hypot(
      ...target.map((v, i) => v - position[i])
    );

    // Dimensions du rectangle COLMAP à cette distance.
    const halfWidth =
      distance * Math.tan(pose.horizontalFov * Math.PI / 360);

    const halfHeight =
      distance * Math.tan(pose.verticalFov * Math.PI / 360);

    // Centre du plan de l'image.
    const center = add(position, scale(forward, distance));

    // Axes COLMAP, indépendants de l'axe vertical du viewer.
    const horizontal = scale(imageRight, halfWidth);
    const vertical = scale(imageUp, halfHeight);

    // Quatre coins dans le repère monde.
    const corners = {
      haut_gauche: add(add(center, scale(horizontal, -1)), vertical),
      haut_droit: add(add(center, horizontal), vertical),
      bas_droit: add(add(center, horizontal), scale(vertical, -1)),
      bas_gauche: add(add(center, scale(horizontal, -1)), scale(vertical, -1))
    };

    // Met à jour la matrice de la caméra après son positionnement.
    camera.updateMatrixWorld(true);

    // Repère réel de la caméra Three.js.
    const cameraPosition = camera.getWorldPosition(
      new THREE.Vector3()
    );

    const cameraForward = camera.getWorldDirection(
      new THREE.Vector3()
    ).normalize();

    const cameraRight = new THREE.Vector3()
      .setFromMatrixColumn(camera.matrixWorld, 0)
      .normalize();

    const cameraUp = new THREE.Vector3()
      .setFromMatrixColumn(camera.matrixWorld, 1)
      .normalize();

    // Étendue réelle des quatre coins dans le repère de la caméra.
    let maxX = 0;
    let maxY = 0;
    let minDepth = Infinity;

    const projectedCorners = {};

    for (const [name, coordinates] of Object.entries(corners)) {
      const relative = new THREE.Vector3(...coordinates)
        .sub(cameraPosition);

      const depth = relative.dot(cameraForward);

      if (depth <= 0) {
        console.error("[COLMAP GoToImageView] Coin derrière la caméra :", name, depth);
        continue;
      }

      const x = relative.dot(cameraRight) / depth;
      const y = relative.dot(cameraUp) / depth;

      maxX = Math.max(maxX, Math.abs(x));
      maxY = Math.max(maxY, Math.abs(y));
      minDepth = Math.min(minDepth, depth);

      projectedCorners[name] = { x, y, depth };
    }

    // FOV vertical minimal permettant de contenir les quatre coins.
    const requiredHalfHeight = Math.max(
      maxY,
      maxX / aspect
    );

    const requiredFov =
      2 * Math.atan(requiredHalfHeight) * 180 / Math.PI;

    // Marge numérique minimale.
    camera.fov = requiredFov + 0.1;

    camera.updateProjectionMatrix();
    syncCamera();

    // Logs de diagnostic.
    console.groupCollapsed("[COLMAP GoToImageView] Cadrage");

    console.log("FOV horizontal image :", pose.horizontalFov, "°");
    console.log("FOV vertical image   :", pose.verticalFov, "°");
    console.log("Viewport             :", rect.width, "x", rect.height);
    console.log("Aspect viewport      :", rect.width / rect.height);
    console.log("Aspect caméra        :", aspect);

    console.log("Centre du plan :", center);
    console.log("Axe horizontal COLMAP :", imageRight);
    console.log("Axe vertical COLMAP   :", imageUp);

    console.log("Coin haut gauche :", corners.haut_gauche);
    console.log("Coin haut droit  :", corners.haut_droit);
    console.log("Coin bas droit   :", corners.bas_droit);
    console.log("Coin bas gauche  :", corners.bas_gauche);

    console.log("Position caméra :", cameraPosition.toArray());
    console.log("Direction caméra :", cameraForward.toArray());
    console.log("Axe horizontal caméra :", cameraRight.toArray());
    console.log("Axe vertical caméra   :", cameraUp.toArray());

    console.log("Projection des coins :", projectedCorners);
    console.log("Étendue horizontale requise :", maxX);
    console.log("Étendue verticale requise   :", maxY);
    console.log("Profondeur minimale         :", minDepth);
    console.log("FOV minimal calculé         :", requiredFov, "°");
    console.log("FOV appliqué Three.js       :", camera.fov, "°");
    console.log("FOV PlayCanvas              :", cameraEntity.camera.fov, "°");

    console.groupEnd();

  } else {
    console.warn(
      "[COLMAP GoToImageView] FOV absent ou invalide :",
      pose
    );
  }

  rememberCamera();
  requestGifCapture();
  setStatus("Caméra placée sur la vue de l’image COLMAP.", "success");
}



function importCamera() {
  if (!canNavigate()) return;

  navigation.clearNavigation();

  try {
    applyCameraString($("cameraValue").value);
    rememberCamera();
    requestGifCapture();
    setStatus("Caméra restaurée.");
  } catch (error) {
    setStatus(error.message, true);
  }
}

function navigationIsActive() {
  return (
    picking ||
    navigation.heldButtons.size > 0 ||
    navigation.pressedKeys.size > 0 ||
    isPrincipalOrbitActive() ||
    navigation?.isAutoOrbit?.() ||
    sceneTools.isAutoEnabled() ||
    sceneTools.isFollowEnabled()
  );
}

function isPrincipalOrbitActive() {
  if (!navigation) return false;

  return Array.from(navigation.heldButtons.values()).some(
    (button) =>
      button.dataset.hold === "orbitPrincipalPositive" ||
      button.dataset.hold === "orbitPrincipalNegative"
  );
}

function getCameraDiagnostics() {
  const p = cameraEntity.getPosition();
  const r = cameraEntity.getRotation();

  return {
    position: [p.x, p.y, p.z],
    rotation: [r.x, r.y, r.z, r.w],
  };
}


function alignPrincipalUp() {
  console.group("[REDRESSEMENT - DIAGNOSTIC ROULIS]");

  const EPSILON = 1e-10;
  const DEG = 180 / Math.PI;
  const toDeg = angle => angle * DEG;

  const angleBetween = (a, b) => {
    if (a.lengthSq() < EPSILON || b.lengthSq() < EPSILON) return null;
    return toDeg(Math.acos(
      THREE.MathUtils.clamp(
        a.clone().normalize().dot(b.clone().normalize()),
        -1,
        1
      )
    ));
  };

  // --------------------------------------------------
  // 1. État initial et repères
  // --------------------------------------------------

  camera.updateMatrixWorld(true);

  if (camera.parent) {
    camera.parent.updateWorldMatrix(true, false);
  }

  const positionBefore = camera.position.clone();
  const targetBefore = target.clone();

  const parentWorldQuaternion = camera.parent
    ? camera.parent.getWorldQuaternion(new THREE.Quaternion())
    : new THREE.Quaternion();

  const parentWorldInverse = parentWorldQuaternion.clone().invert();

  const quaternionBefore = camera.getWorldQuaternion(
    new THREE.Quaternion()
  );

  const principalAxisName = getPrincipalAxisName();
  const principalAxis = getPrincipalAxis().clone().normalize();

  const savedVertical = savedVerticalAxis
    ? savedVerticalAxis.clone().normalize()
    : new THREE.Vector3(0, 0, 1);

  const worldZ = new THREE.Vector3(0, 0, 1);

  console.log("[AXES DE RÉFÉRENCE]", {
    principalAxisName,
    principalAxis: principalAxis.toArray(),
    savedVertical: savedVertical.toArray(),
    worldZ: worldZ.toArray(),
    principalVsSavedDeg: angleBetween(principalAxis, savedVertical),
    principalVsWorldZDeg: angleBetween(principalAxis, worldZ),
    savedVsWorldZDeg: angleBetween(savedVertical, worldZ),
    hasSavedVertical: !!savedVerticalAxis,
    hasCameraParent: !!camera.parent,
    parentWorldQuaternion: parentWorldQuaternion.toArray(),
  });

  // --------------------------------------------------
  // 2. Repère caméra actuel, exprimé dans le monde
  // --------------------------------------------------

  const cameraForward = new THREE.Vector3(0, 0, -1)
    .applyQuaternion(quaternionBefore)
    .normalize();

  const screenUpBefore = new THREE.Vector3(0, 1, 0)
    .applyQuaternion(quaternionBefore)
    .normalize();

  const screenRightBefore = new THREE.Vector3(1, 0, 0)
    .applyQuaternion(quaternionBefore)
    .normalize();

  const cameraUpHint = camera.up.clone()
    .applyQuaternion(parentWorldQuaternion)
    .normalize();

  console.log("[CAMÉRA AVANT - REPÈRE MONDE]", {
    position: camera.getWorldPosition(new THREE.Vector3()).toArray(),
    target: targetBefore.toArray(),
    forward: cameraForward.toArray(),
    screenUp: screenUpBefore.toArray(),
    screenRight: screenRightBefore.toArray(),
    cameraUpHint: cameraUpHint.toArray(),
    cameraUpHintVsScreenUpDeg: angleBetween(
      cameraUpHint.clone().addScaledVector(
        cameraForward,
        -cameraUpHint.dot(cameraForward)
      ),
      screenUpBefore
    ),
  });

  // --------------------------------------------------
  // 3. Décomposition de la verticale enregistrée
  // --------------------------------------------------

  function computeRoll(referenceAxis, label) {
    const V = referenceAxis.clone().normalize();
    const U = screenUpBefore;
    const R = screenRightBefore;
    const F = cameraForward;

    // Coordonnées de la verticale enregistrée
    // dans le repère de la caméra actuelle.
    const componentRight = V.dot(R);
    const componentUp = V.dot(U);
    const componentForward = V.dot(F);

    // Angle 3D entre les deux verticales.
    const angle3D = angleBetween(V, U);

    // Roulis : angle dans le plan de l'image.
    const roll = Math.atan2(
      componentRight,
      componentUp
    );

    // Inclinaison dans le plan vertical de visée.
    const inclination = Math.atan2(
      -componentForward,
      Math.hypot(componentRight, componentUp)
    );

    // Projection de la verticale enregistrée sur le plan image.
    const projected = V.clone()
      .addScaledVector(F, -componentForward);

    const projectionLength = projected.length();

    if (projectionLength < EPSILON) {
      console.warn(`[${label}] Projection dégénérée.`);
      return {
        label,
        valid: false,
        angle3D,
        roll: null,
        rollDeg: null,
      };
    }

    projected.normalize();

    const cross = new THREE.Vector3()
      .crossVectors(U, projected);

    const projectedRoll = Math.atan2(
      F.dot(cross),
      THREE.MathUtils.clamp(U.dot(projected), -1, 1)
    );

    const rotationAxis = new THREE.Vector3()
      .crossVectors(V, U);

    if (rotationAxis.lengthSq() > EPSILON) {
      rotationAxis.normalize();
    }

    const result = {
      label,

      // Vecteurs utilisés
      referenceAxis: V.toArray(),
      screenUp: U.toArray(),
      screenRight: R.toArray(),
      cameraForward: F.toArray(),

      // Coordonnées de V dans le repère caméra
      componentRight,
      componentUp,
      componentForward,

      // Angles
      angle3DDeg: angle3D,
      rollDeg: toDeg(roll),
      inclinationDeg: toDeg(inclination),
      projectedRollDeg: toDeg(projectedRoll),

      // Vérification géométrique
      projectionLength,
      projectedVertical: projected.toArray(),
      rotationAxis: rotationAxis.toArray(),
      rotationAxisVsForward: rotationAxis.lengthSq() > EPSILON
        ? rotationAxis.dot(F)
        : null,

      dotUp: V.dot(U),
      dotRight: V.dot(R),
      dotForward: V.dot(F),

      cross: cross.toArray(),
    };

    console.log(`[${label}] DÉCOMPOSITION COMPLÈTE`, result);

    return {
      ...result,
      valid: true,
      angle: roll,
      angleDeg: toDeg(roll),
      desiredScreenUpVector: projected,
    };
  }

  const principalRoll = computeRoll(
    principalAxis,
    `AXE PRINCIPAL (${principalAxisName})`
  );

  const savedRoll = computeRoll(
    savedVertical,
    "VERTICALE ENREGISTRÉE"
  );

  const worldRoll = computeRoll(
    worldZ,
    "Z MONDE (COMPARAISON)"
  );

 
  // --------------------------------------------------
  // 4. Correction : Z monde inchangé / verticale custom
  // --------------------------------------------------

  if (!principalRoll.valid) {
    console.error("[REDRESSEMENT] Correction impossible.");
    console.groupEnd();
    return;
  }

  let angle;
  let angleDeg;
  let correctionAxis;
  let desiredScreenUp;

  if (principalAxisName === "z") {
    // BRANCHE HISTORIQUE :
    // Conserver exactement le calcul et le comportement existants.
    angle = principalRoll.angle;
    angleDeg = principalRoll.angleDeg;
    correctionAxis = cameraForward.clone();
    desiredScreenUp = principalRoll.desiredScreenUpVector.clone();

    console.log("[CORRECTION Z MONDE - MODE HISTORIQUE]", {
      rollDeg: angleDeg,
      correctionAxis: correctionAxis.toArray(),
      unchangedLegacyCalculation: true,
    });

  } else {
    // BRANCHE VERTICALE PERSONNALISÉE :
    // Comparaison des axes projetés dans le plan monde Y,Z.
    // Les axes sont non orientés : V et -V représentent
    // la même verticale. On retient donc l'angle aigu.

    const U = screenUpBefore.clone();
    const V = principalAxis.clone();

    const UYZ = new THREE.Vector2(U.y, U.z);
    const VYZ = new THREE.Vector2(V.y, V.z);

    const lengthU = UYZ.length();
    const lengthV = VYZ.length();

    if (lengthU < EPSILON || lengthV < EPSILON) {
      console.error("[REDRESSEMENT] Projection YZ dégénérée.", {
        UYZ: UYZ.toArray(),
        VYZ: VYZ.toArray(),
      });
      console.groupEnd();
      return;
    }

    UYZ.divideScalar(lengthU);
    VYZ.divideScalar(lengthV);

    // Angle orienté de U vers V dans le repère direct (Y,Z),
    // dont la normale est +X.
    const crossYZ = UYZ.x * VYZ.y - UYZ.y * VYZ.x;
    const dotYZ = UYZ.dot(VYZ);

    let signedAngle = Math.atan2(crossYZ, dotYZ);

    // Réduction modulo PI : comparaison d'axes non orientés.
    if (signedAngle > Math.PI / 2) {
      signedAngle -= Math.PI;
    } else if (signedAngle < -Math.PI / 2) {
      signedAngle += Math.PI;
    }

    angle = signedAngle;
    angleDeg = toDeg(angle);

    correctionAxis = new THREE.Vector3(1, 0, 0);

    // Nouvelle verticale écran après rotation autour de X monde.
    const correctionPreview = new THREE.Quaternion()
      .setFromAxisAngle(correctionAxis, angle);

    desiredScreenUp = screenUpBefore.clone()
      .applyQuaternion(correctionPreview)
      .normalize();

    console.log("[PROJECTION VERTICALE - PLAN MONDE YZ]", {
      screenUpBefore: U.toArray(),
      principalAxis: V.toArray(),
      projectionU_YZ: UYZ.toArray(),
      projectionV_YZ: VYZ.toArray(),
      projectionLengthU: lengthU,
      projectionLengthV: lengthV,
      dotYZ,
      crossYZ,
      rawAngleDeg: toDeg(Math.atan2(crossYZ, dotYZ)),
      correctionAngleDeg: angleDeg,
      correctionAxis: correctionAxis.toArray(),
      desiredScreenUpAfter: desiredScreenUp.toArray(),
    });
  }

  console.log("[REDRESSEMENT] CORRECTION RETENUE", {
    principalAxisName,
    correctionAngleDeg: angleDeg,
    correctionAxis: correctionAxis.toArray(),
    legacyWorldRollDeg: worldRoll.rollDeg,
    principalRollDeg: principalRoll.rollDeg,
    principalAngle3DDeg: principalRoll.angle3DDeg,
  });

  if (Math.abs(angle) < EPSILON) {
    console.info("[REDRESSEMENT] Correction angulaire négligeable.");
    console.groupEnd();
    return;
  }

  // Rotation dans le repère monde autour de l'axe retenu.
  const correction = new THREE.Quaternion()
    .setFromAxisAngle(correctionAxis, angle);

  const quaternionAfterWorld = correction.clone()
    .multiply(quaternionBefore)
    .normalize();

  // Conversion monde -> local.
  const quaternionAfterLocal = parentWorldInverse.clone()
    .multiply(quaternionAfterWorld)
    .normalize();

  const desiredScreenUpLocal = desiredScreenUp.clone()
    .applyQuaternion(parentWorldInverse)
    .normalize();

  camera.position.copy(positionBefore);
  target.copy(targetBefore);
  camera.up.copy(desiredScreenUpLocal);
  camera.quaternion.copy(quaternionAfterLocal);
  camera.updateMatrixWorld(true);

  console.log("[CORRECTION AVANT SYNCHRONISATION]", {
    angleDeg,
    correctionAxis: correctionAxis.toArray(),
    quaternionBeforeWorld: quaternionBefore.toArray(),
    quaternionAfterWorld: quaternionAfterWorld.toArray(),
    quaternionAfterLocal: quaternionAfterLocal.toArray(),
    cameraUpLocal: camera.up.toArray(),
  });

  // --------------------------------------------------
  // 5. Synchronisation PlayCanvas
  // --------------------------------------------------

  syncCamera();

  // --------------------------------------------------
  // 6. Vérification après synchronisation
  // --------------------------------------------------

  camera.updateMatrixWorld(true);

  const quaternionFinal = camera.getWorldQuaternion(
    new THREE.Quaternion()
  );

  const screenUpFinal = new THREE.Vector3(0, 1, 0)
    .applyQuaternion(quaternionFinal)
    .normalize();

  const screenRightFinal = new THREE.Vector3(1, 0, 0)
    .applyQuaternion(quaternionFinal)
    .normalize();

  const forwardFinal = new THREE.Vector3(0, 0, -1)
    .applyQuaternion(quaternionFinal)
    .normalize();

  function finalResidual(referenceAxis, label) {
    const desired = referenceAxis.clone()
      .addScaledVector(
        forwardFinal,
        -referenceAxis.dot(forwardFinal)
      );

    if (desired.lengthSq() < EPSILON) return null;

    desired.normalize();

    const cross = new THREE.Vector3()
      .crossVectors(screenUpFinal, desired);

    return {
      label,
      residualDeg: toDeg(Math.atan2(
        forwardFinal.dot(cross),
        THREE.MathUtils.clamp(screenUpFinal.dot(desired), -1, 1)
      )),
      screenUpFinal: screenUpFinal.toArray(),
      screenRightFinal: screenRightFinal.toArray(),
      forwardFinal: forwardFinal.toArray(),
      desiredScreenUp: desired.toArray(),
    };
  }

  const principalResidual = finalResidual(
    principalAxis,
    `AXE PRINCIPAL (${principalAxisName})`
  );

  const worldResidual = finalResidual(
    worldZ,
    "Z MONDE"
  );

  console.log("[VÉRIFICATION FINALE]", {
    principalAxisName,
    principalResidual,
    worldResidual,
    appliedAngleDeg: quaternionBefore.angleTo(quaternionFinal) * DEG,
    positionUnchanged:
      camera.position.distanceTo(positionBefore) < EPSILON,
    targetUnchanged:
      target.distanceTo(targetBefore) < EPSILON,
    forwardBefore: cameraForward.toArray(),
    forwardAfter: forwardFinal.toArray(),
    forwardUnchanged:
      cameraForward.distanceTo(forwardFinal) < EPSILON,
  });

  console.groupEnd();
}


function setSplatFilterMode(value) {
  splatFilterMode = ["sphere", "box", "box2d"].includes(value)
    ? value
    : "box";

  selectSplatRoiMode();

  // Si le curseur est déjà sous 100 %, choisir un axe
  // pour ce nouveau mode.
  if (
    splatRadiusPercent < 100 &&
    splatRoi.reference &&
    splatRoi.type !== SPLAT_ROI_TYPES.SPHERE
  ) {
    if (splatRoi.type === SPLAT_ROI_TYPES.BOX_3D) {
      splatRoi.shrinkAxis = getSplatRadiusAxisIndex(
        splatRoi.reference.axes
      );
    } else {
      splatRoi.shrinkAxis = getSplatRadiusAxisIndex([
        splatRoi.reference.u,
        splatRoi.reference.v,
      ]);
    }

    rebuildSplatRoi();
  }

  updateSplatRotationControl();

  for (const layer of splatLayers) {
    applySplatOpacity(layer);
  }

  updateSplatBounds();
}

function installUI() {
  $("fit").addEventListener("click", () => {
    if (!canNavigate()) return;

    navigation.clearNavigation();
    navigation.fitToView(getSplatFilterBounds());
  });

  $("defineVertical").addEventListener("click", navigation.defineVertical);
  $("exportCam").addEventListener("click", exportCamera);
  $("exportSplat").addEventListener("click", exportSplatFile);
  $("importCam").addEventListener("click", importCamera);
  $("goToImageView").addEventListener("click", goToImageView);

  $("principalAxis").addEventListener("change", () => {
    navigation.clearNavigation();
    measurement?.reset();
    updatePrincipalAxisHelp();

    if (splatLayers.length) {
      const coordinates = gatherSplatCoordinates(splatLayers);

      updateSplat2DDistribution(coordinates);

      for (const layer of splatLayers) {
        applySplatOpacity(layer);
      }

      updateSplatBounds();
    }
  });
  $("lockPrincipalRotation").addEventListener("change", () => {
    navigation.clearNavigation();

    setStatus(
      $("lockPrincipalRotation").checked
        ? `Rotations verrouillées sur l’axe ${getPrincipalAxisLabel()}.`
        : "Rotations libres réactivées."
    );
  });

  $("alignPrincipalUp").addEventListener("click", () => {
    if (!canNavigate()) return;

    navigation.clearNavigation();
    alignPrincipalUp();
  });

  $("backgroundColor").addEventListener("input", applyBackgroundColor);
  $("splatOpacity").addEventListener("input", (event) => {
    setSplatOpacity(Number(event.target.value) / 100);
    $("splatOpacityValue").value = `${event.target.value} %`;
  });

  $("splatFilterMode").addEventListener("change", (event) => {
    setSplatFilterMode(event.target.value);
    updateSplatTranslationControl();
  });

  $("showSplatShrinkBox").addEventListener("change", (event) => {
    const visible = event.target.checked;

    if (visible && !splatRoi.geometry) {
      selectSplatRoiMode();
    }

    splatBounds?.setVisible(visible);

    updateSplatRotationControl();
    updateSplatTranslationControl();

    if (visible) {
      updateSplatBounds();
    }
  });

  $("splatRadius").addEventListener("input", (event) => {
    setSplatRadius(Number(event.target.value));
  });

  $("splatRotation").addEventListener("input", (event) => {
    setSplatRotation(event.target.value);
  });

  $("splatTranslation").addEventListener("input", (event) => {
    setSplatTranslation(event.target.value);
  });
  
  $("wireColor").addEventListener("input", (event) => gpkgLayer?.setColor(event.target.value));
  $("colmapPointSize").addEventListener("input", (event) => gpkgLayer?.setPointSize(Number(event.target.value) / 2));
  for (const kind of ["roof", "facade"]) {
    $(`city${kind === "roof" ? "Roof" : "Facade"}Opacity`).addEventListener("input", (event) => {
      cityLayer?.setOpacity(kind, Number(event.target.value));
      $(`city${kind === "roof" ? "Roof" : "Facade"}OpacityValue`).value = `${event.target.value} %`;
    });
  }

  $("togglePanel").addEventListener("click", () => {
    navigation.clearNavigation();

    const collapsed = $("panel").classList.toggle("collapsed");
    const button = $("togglePanel");

    button.textContent = collapsed ? "+" : "−";
    button.setAttribute("aria-expanded", String(!collapsed));
    button.setAttribute(
      "aria-label",
      collapsed ? "Développer le panneau" : "Réduire le panneau"
    );
  });

  // toggleSceneInfo est installé par scene-tools.js.

  $("flipUp").addEventListener("change", () => {
    if (!canNavigate()) return;

    navigation.clearNavigation();
    measurement?.reset();

    applyUpFlip();
    colmapLayer?.setFlipUp($("flipUp").checked);
    lidarLayer?.setFlipUp($("flipUp").checked);
    gpkgLayer?.setFlipUp($("flipUp").checked);
    cityLayer?.setFlipUp($("flipUp").checked);

    computeSceneBounds();
    syncCamera();
    requestGifCapture();

    if (!collisionBlockedReason) {
      collision.checkCurrentCollisionPosition(collisionIsEnabled());
    }

    setStatus(
      `Axe Y ${$("flipUp").checked ? "vers le bas" : "vers le haut"} · vue conservée.`
    );

    // Après le statut général, pour préserver un éventuel avertissement GPX.
    sceneTools.rebuildTrack();
  });

  $("collisionEnabled").addEventListener("change", async () => {
    navigation.clearNavigation();

    if (collisionBlockedReason) {
      $("collisionEnabled").checked = false;
      collision.setCollisionStatus(collisionBlockedReason);
      refreshUI();
      return;
    }

    if (!$("collisionEnabled").checked) {
      collision.reset();
      collision.setCollisionStatus("Anticollision désactivée.");
      return;
    }
    splatFilterMode = $("splatFilterMode").value === "sphere"
      ? "sphere"
      : "box";

    if (!sceneReady) {
      collision.setCollisionStatus(
        "L’anticollision sera préparée au prochain chargement."
      );
      return;
    }

    isLoading = true;
    refreshUI();

    try {
      await prepareCollision();
    } finally {
      isLoading = false;

      if (!disposed) {
        progress.hide();
        refreshUI();
      }
    }
  });

  for (const id of ["collisionDensity", "collisionMargin"]) {
    $(id).addEventListener("input", () => {
      $(`${id}Value`).value = $(id).value;

      if (!collisionBlockedReason) {
        collision.checkCurrentCollisionPosition(collisionIsEnabled());
      }
    });
  }

  $("gifStart").addEventListener("click", () => {
    gifRecorder.start(sceneReady);
    refreshUI();
  });

  $("gifStop").addEventListener("click", async () => {
    navigation.clearNavigation();

    try {
      await gifRecorder.stopAndExport({
        sceneReady,
        nextFrame: nextRenderedFrame,
      });
    } catch (error) {
      setStatus(`Export GIF impossible : ${error?.message || error}`, true);
    } finally {
      refreshUI();
    }
  });

  $("gifCancel").addEventListener("click", () => {
    gifRecorder.cancel(sceneReady);
    refreshUI();
  });
}

function installDnD() {
  let depth = 0;

  window.addEventListener("dragenter", (event) => {
    event.preventDefault();

    if (!Array.from(event.dataTransfer?.types ?? []).includes("Files")) {
      return;
    }

    depth++;
    $("drop").style.display = "flex";
  });

  window.addEventListener("dragover", (event) => event.preventDefault());

  window.addEventListener("dragleave", (event) => {
    event.preventDefault();
    depth = Math.max(0, depth - 1);
    if (!depth) $("drop").style.display = "none";
  });

  window.addEventListener("drop", (event) => {
    event.preventDefault();
    depth = 0;
    $("drop").style.display = "none";
    void handleDroppedFiles(event.dataTransfer?.files, event.dataTransfer?.items);
  });
}

$("flipUp").checked = ["1", "true"].includes(params.get("flipUp"));

if (pendingCamera !== null) {
  $("cameraValue").value = pendingCamera;
}

updateKeyboardHelp();
updatePrincipalAxisHelp();

async function initialize() {
  isLoading = true;
  refreshUI();
  loadingStep("Initialisation du moteur graphique…");

  try {
    const graphicsDevice = await pc.createGraphicsDevice(canvas, {
      deviceTypes: ["webgl2"],
      antialias: false,
      alpha: false,
      preserveDrawingBuffer: true,
    });

    app = new pc.Application(canvas, { graphicsDevice });

    
    app.setCanvasFillMode(pc.FILLMODE_NONE);
    app.setCanvasResolution(pc.RESOLUTION_AUTO);

    app.graphicsDevice.maxPixelRatio = Math.min(
      window.devicePixelRatio || 1,
      2
    );

    app.scene.gsplatCentersEnabled = true;
  app.on("update", applySplatDepthWrite);
  $("splatOcclusion").addEventListener("change", applySplatDepthWrite);
  applyOverlayOcclusion();
  $("splatOcclusion").addEventListener("change", applyOverlayOcclusion);
  $("splatPoints").addEventListener("change", () => setSplatPointsMode($("splatPoints").checked));
  $("colmapOcclusion").addEventListener("change", applyOverlayOcclusion);
  $("facadeNearSplats").addEventListener("change", () => cityLayer?.setFacadeNearSplats($("facadeNearSplats").checked));
    layerManager = createLayerManager($("layerList"), { onFocus: focusOnLayer });

    cameraEntity = new pc.Entity("Camera");
    cameraEntity.addComponent("camera", {
      clearColor: hexToColor($("backgroundColor").value),
      fov: camera.fov,
      nearClip: camera.near,
      farClip: camera.far,
    });

    app.root.addChild(cameraEntity);
    
    
    splatBounds = createSplatBounds(app);
    splatBounds.setVisible($("showSplatShrinkBox").checked);
    
    picker = new pc.Picker(app, 1, 1, true);

    collision = createCollisionSystem({
      getFlipUp: () => $("flipUp").checked,
      getThreshold: () => Number($("collisionDensity").value),
      getMargin: () => Number($("collisionMargin").value),
      getSceneRadius: () => sceneRadius,
      getCenters: () => centers,
      getSceneCount: () => sceneCount,
      getCamera: () => camera,
      getTarget: () => target,
      setStatus,
      sleep,
    });

    memoryWatchdog = createMemoryWatchdog({
      getSceneCount: () => sceneCount,
      maxCollisionSplats: MAX_COLLISION_SPLATS,
      onDisableCollision: disableCollisionForMemory,
    });

    memoryWatchdog.start();

    gifRecorder = createGifRecorder({
      getCanvas: () => canvas,
      canNavigate,
      isLoading: () => isLoading,
      renderNow: () => {},
    });

    navigation = createNavigationSystem({
      canvas,
      camera,
      target,
      inputBindings: NAVIGATION_INPUT_BINDINGS,
      getSceneRadius: () => sceneRadius,
      getSceneCenter: getVisibleSceneCenter,
      getSceneBox: () => sceneBox,
      fitToPoints: fitViewToPointsInside,
      getCanNavigate: canNavigate,
      getCanDefineVertical: canDefineVertical,
      getPrincipalAxis,
      setPrincipalAxis,
      getSavedVerticalAxis,
      setSavedVerticalAxis,
      hasCustomPrincipalAxis: () => getPrincipalAxisName() === "custom",
      getPrincipalAxisName: getPrincipalAxisLabel,
      getCameraDiagnostics: getCameraDiagnostics,
      isRotationLocked: () => $("lockPrincipalRotation").checked,
      getSpeedValue: () => 10,
      getKeyboardLayout: () => "azerty",

      navigateWithCollision: (move, enabled) =>
        collision.navigateWithCollision(() => {
          const before = camera.position.clone();
          const beforeTarget = target.clone();

          move(); // déplacement demandé par navigation

          const requested = camera.position.clone().sub(before);
          const constrained =
            sceneTools?.moveAlongTrackFromWorldDelta?.(requested);

          if (constrained) {
            camera.position.copy(before).add(constrained);
            target.copy(beforeTarget).add(constrained);
          }
        }, enabled && collisionIsEnabled()),

      syncCamera,
      setCompassVerticalAxis: (up) => {
        const right = new THREE.Vector3()
          .setFromMatrixColumn(camera.matrixWorld, 0)
          .normalize();

        compass?.setVerticalAxis(up, right);
        syncCamera();
      },
      requestGifCapture,
      selectPointInView,
      selectPivotAt: selectPivotAtPixel,
      getViewAxisDepth,
      pickImageAt: pickImageAtPixel,
      setStatus,
    });

    compass = createCompass({
      container,
      onReset: () => navigation?.setTopDownNorthUp(),
      onYaw: (dx) => navigation?.yawFromCompass(dx),
      onAlign: () => navigation?.setAxisAlignedView(),
    });

    sceneTools = createSceneTools({
      getState: () => ({
        ready: sceneReady,
        blocked:
          disposed ||
          uiIsBlocked() ||
          picking ||
          Boolean(measurement?.isActive()),
        entity: splatEntity,
        box: sceneBox,
        radius: sceneRadius,
        flipUp: $("flipUp").checked,
      }),

      camera,
      target,
      getPrincipalAxis,
      clearNavigation: () => navigation?.clearNavigation(),
      resetMeasurement: () => measurement?.reset(),
      syncCamera,
      requestCapture: requestGifCapture,
      refreshAppUI: refreshUI,
      setStatus,
    });

    measurement = createMeasurementSystem({
      canvas,
      container,
      camera,
      getCenters: () => centers,
      getVertexAt: (clientX, clientY) => {
        const rect = canvas.getBoundingClientRect();
        return findVertexAtPixel({
          sources: collectPivotSources(),
          camera: {
            matrix: cameraEntity.getWorldTransform().data,
            fov: cameraEntity.camera.fov,
            horizontalFov: cameraEntity.camera.horizontalFov,
          },
          px: clientX - rect.left,
          py: clientY - rect.top,
          width: rect.width,
          height: rect.height,
        });
      },

      getAbsoluteCoordinates: (point) =>
        sceneTools.getAbsoluteCoordinates(point),

      getModelMatrix: () => {
        const matrix = new THREE.Matrix4();

        if (splatEntity) {
          matrix.fromArray(splatEntity.getWorldTransform().data);
        }

        return matrix;
      },

      getSceneRadius: () => sceneRadius,
      getPrincipalAxis,

      canMeasure: () =>
        !!app &&
        !disposed &&
        sceneReady &&
        !uiIsBlocked() &&
        !picking,

      clearNavigation: () => navigation.clearNavigation(),
      setStatus,
      pickTolerancePx: 4,
      neighborhoodRadiusRatio: 0.005,
      horizontalSnapAngleDeg: 5,
      verticalSnapAngleDeg: 5,
    });

    navigation.installMouseControls();
    navigation.installHeldButtons();
    navigation.installKeyboard();
      
      console.info("[APP] Initialisation COLMAP…");

      colmapLayer = createColmapLayer({
        app,
        setStatus,
        getRootPlacement: currentColmapPlacement,
        isGeoreferenced: () => Boolean(sceneTools?.getGeoref?.()),
        getSceneRadius: () => sceneRadius,
        getFlipUp: () => $("flipUp").checked,
        getViewerPosition: () => camera.position.toArray(),
        getViewerDirection: () => camera.getWorldDirection(new THREE.Vector3()).toArray(),
        getViewerTarget: () => sceneCenter.toArray(),
        worldToScreen: (point, out) => projectToScreen(point, out),
        pixelScaleAt,
        registerLayer: (layer) => layerManager.add(layer),
        registerGroup: (group) => layerManager.addGroup(group),
        onBoundsChanged: (bounds, frame) => applyFreeBounds(colmapBox, bounds, frame),
        onGauge: (file) => sceneTools?.importGaugeFile(file),
      });

      console.info("[APP] COLMAP initialisé.");

      gpsLayer = createGpsLayer({
        app,
        registerLayer: (layer) => layerManager.add(layer),
        onClear: () => sceneTools?.clearGpsTrack(),
      });

      lidarLayer = createLidarLayer({
        app,
        setStatus,
        getFlipUp: () => $("flipUp").checked,
        getMaxPoints: () => Number($("lidarMaxPoints").value),
        getGeoref: () => sceneTools?.getGeoref() ?? null,
        adoptFrame: (frame) => sceneTools?.adoptFrame(frame) ?? null,
        registerGroup: (group) => layerManager.addGroup(group),
        onBoundsChanged: (bounds, frame) => applyFreeBounds(lidarBox, bounds, frame),
      });

      gpkgLayer = createGpkgLayer({
        app,
        setStatus,
        getFlipUp: () => $("flipUp").checked,
        getGeoref: () => sceneTools?.getGeoref() ?? null,
        adoptFrame: (frame) => sceneTools?.adoptFrame(frame) ?? null,
        registerGroup: (group) => layerManager.addGroup(group),
        onBoundsChanged: (bounds, frame) => {
          const framed = frame && !hasFreeData() && !splatLayers.length;
          applyFreeBounds(wireBox, bounds, framed);
        },
      });
      gpkgLayer.setColor($("wireColor").value || DEFAULT_WIRE_COLOR);
      gpkgLayer.setPointSize(Number($("colmapPointSize").value) / 2);

      cityLayer = createCityJsonLayer({
        app,
        setStatus,
        getFlipUp: () => $("flipUp").checked,
        getSplatCenters: () => splatLayers.map(worldSplatCenters),
        getGeoref: () => sceneTools?.getGeoref() ?? null,
        adoptFrame: (frame) => sceneTools?.adoptFrame(frame) ?? null,
        registerGroup: (group) => layerManager.addGroup(group),
        onLayerCountChanged: (count) => {
          for (const option of document.querySelectorAll("[data-cityjson-option]")) {
            option.hidden = count === 0;
          }
        },
        onBoundsChanged: (bounds, frame) => {
          const framed = frame && !hasFreeData() && !splatLayers.length;
          applyFreeBounds(wireBox, bounds, framed);
        },
      });
      cityLayer.setOpacity("roof", Number($("cityRoofOpacity").value));
      cityLayer.setOpacity("facade", Number($("cityFacadeOpacity").value));

      installUI();
      installDnD();

      app.on("update", (dt) => {
        if (disposed) return;

        navigation?.frame(dt);
        sceneTools?.frame(dt);
        lidarLayer?.refreshPlacement();
        gpkgLayer?.refreshPlacement();
        colmapLayer?.refreshPlacement();
        cityLayer?.refreshPlacement();
        colmapLayer?.frame();

        // Peut être null pendant init/teardown.
        if (gpsLayer && sceneTools?.getGpsTrack) {
          gpsLayer.update(sceneTools.getGpsTrack());
          gpsLayer.refreshUI(uiIsBlocked());
        }
      });

    app.on("postrender", () => {
      measurement?.render();

        gifRecorder.processCapture({
          sceneReady,
          documentHidden: document.hidden,
          navigationIsActive,
          signature: cameraCaptureSignature(),
          continuous:
            isPrincipalOrbitActive() ||
            navigation?.isAutoOrbit?.() ||
            sceneTools.isAutoEnabled(),
          realtime: sceneTools.isAutoEnabled() || Boolean(navigation?.isAutoOrbit?.()),
          cameraQuaternion: camera.quaternion,
          cameraPosition: camera.position,
        });
    });

    // La rotation automatique et le suivi GPS (suivi ou début → fin) sont exclusifs.
    const orbitInput = $("autoOrbitEnabled");
    const gpsInputs = ["gpsFollowEnabled", "gpsAutoEnabled"].map((id) => $(id));
    orbitInput.addEventListener("change", () => {
      navigation.setAutoOrbit(orbitInput.checked);
      if (!orbitInput.checked) return;
      for (const input of gpsInputs) {
        if (!input.checked) continue;
        input.checked = false;
        input.dispatchEvent(new Event("change"));
      }
    });
    for (const input of gpsInputs) {
      input.addEventListener("change", () => {
        if (!input.checked || !orbitInput.checked) return;
        orbitInput.checked = false;
        navigation.setAutoOrbit(false);
      });
    }

    app.start();
    
    console.log("[CAMERA DIAGNOSTIC]", {
      cameraEntity,
      cameraEnabled: cameraEntity.camera.enabled,
      entityEnabled: cameraEntity.enabled,
      priority: cameraEntity.camera.priority,
      layers: cameraEntity.camera.layers,
      cameraSystem: app.systems.camera,
      cameraComponents: app.root.findComponents("camera").map(c => ({
        entity: c.entity.name,
        enabled: c.enabled,
        entityEnabled: c.entity.enabled,
        priority: c.priority,
        layers: c.layers,
      })),
    });

    const resizeObserver = new ResizeObserver(resizeViewer);
    resizeObserver.observe(container);

    window.addEventListener("pagehide", (event) => {
      if (event.persisted) return;

      disposed = true;

      memoryWatchdog?.dispose();
      memoryWatchdog = null;

      navigation.clearNavigation();
      measurement?.dispose();
      measurement = null;

      gifRecorder.cancel(false);
      gifRecorder.clearDownload();

      resizeObserver.disconnect();
      picker?.destroy();
      picker = null;

      releaseScene();
      sceneTools?.dispose();
      sceneTools = null;

        colmapLayer?.dispose();
        colmapLayer = null;

        gpsLayer?.dispose();
        gpsLayer = null;

        lidarLayer?.dispose();
        lidarLayer = null;

        gpkgLayer?.dispose();
        gpkgLayer = null;

        cityLayer?.dispose();
        cityLayer = null;
    
      progress.dispose();
      app?.destroy();
      app = null;
      cameraEntity = null;
    });

    resizeViewer();

    isLoading = false;
    progress.hide();
    refreshUI();

    const file = params.get("file");

    if (file) {
      await resetAndLoad(file, filenameFromUrl(file));
    } else {
      setStatus("Ouvre un fichier .sog, .ply, .splat ou .ksplat.");
    }
  } catch (error) {
    if (disposed) return;

    console.error("Initialisation PlayCanvas :", error);
    isLoading = false;
    fatalError = true;
    progress.hide();

    setStatus(
      `Initialisation impossible : ${error?.message || error}`,
      true
    );

    refreshUI();
  }
}

void initialize();
