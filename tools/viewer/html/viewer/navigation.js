import * as THREE from "three";
import { northAxis, northScreenAngleDeg } from "./compass.js";

export function selectionZoom(start, end, viewport) {
  const x0 = Math.max(0, Math.min(viewport.width, start.x - viewport.left));
  const y0 = Math.max(0, Math.min(viewport.height, start.y - viewport.top));
  const x1 = Math.max(0, Math.min(viewport.width, end.x - viewport.left));
  const y1 = Math.max(0, Math.min(viewport.height, end.y - viewport.top));
  if (viewport.width <= 0 || viewport.height <= 0 ||
      Math.abs(x1 - x0) < 5 || Math.abs(y1 - y0) < 5) return null;
  return {
    x: (x0 + x1) / viewport.width - 1,
    y: 1 - (y0 + y1) / viewport.height,
    scale: Math.max(Math.abs(x1 - x0) / viewport.width, Math.abs(y1 - y0) / viewport.height),
    left: viewport.left + Math.min(x0, x1),
    top: viewport.top + Math.min(y0, y1),
    width: Math.abs(x1 - x0),
    height: Math.abs(y1 - y0),
  };
}

export function selectionContains(camera, box, viewport) {
  const minX = box.left, maxX = box.left + box.width;
  const minY = box.top, maxY = box.top + box.height;
  const view = new THREE.Vector3();
  const ndc = new THREE.Vector3();
  return (point) => {
    view.copy(point).applyMatrix4(camera.matrixWorldInverse);
    if (view.z >= 0) return false;
    ndc.copy(view).applyMatrix4(camera.projectionMatrix);
    const x = viewport.left + (ndc.x + 1) / 2 * viewport.width;
    const y = viewport.top + (1 - ndc.y) / 2 * viewport.height;
    return x >= minX && x <= maxX && y >= minY && y <= maxY;
  };
}

export function createNavigationSystem({
  canvas,
  camera,
  target,
  inputBindings = {},
  fitToPoints,
  getSceneRadius,
  getSceneCenter,
  getSceneBox,
  getCanNavigate,
  getCanDefineVertical = getCanNavigate,
  getPrincipalAxis,
  setPrincipalAxis,
  getSavedVerticalAxis,
  setSavedVerticalAxis,
  hasCustomPrincipalAxis = () => false,
  getPrincipalAxisName,
  getCameraDiagnostics,
  isRotationLocked,
  getSpeedValue,
  getKeyboardLayout,
  navigateWithCollision,
  syncCamera,
  setCompassVerticalAxis,
  requestGifCapture,
  selectPointInView,
  selectPivotAt,
  getViewAxisDepth = () => null,
  pickImageAt,
  setStatus,
}) {
  const pressedKeys = new Set();
  const heldButtons = new Map();

  const lookBinding = {
    button: 0,
    modifier: null,
    ...inputBindings.look,
  };

  // event.key est normalisé en minuscules dans actionForKey().
  const commonKeys = Object.fromEntries(
    Object.entries({
      ArrowUp: "forward",
      ArrowDown: "backward",
      ArrowLeft: "left",
      ArrowRight: "right",
      ...inputBindings.arrows,
    }).map(([key, action]) => [key.toLowerCase(), action])
  );

  let mouseDrag = null;
  let wheelTimer = null;
  let lastSceneBox = null;

  // Dernière position connue de la souris sur le canvas (px CSS).
  // Sert à orienter la molette selon l’axe pointé.
  let lastPointer = {
    x: canvas.clientWidth * 0.5,
    y: canvas.clientHeight * 0.5,
  };

  let mouseControlsInstalled = false;
  let heldButtonsInstalled = false;
  let keyboardInstalled = false;

  function actionForKey(key) {
    const layout = getKeyboardLayout() === "azerty"
      ? {
          z: "forward",
          s: "backward",
          q: "left",
          d: "right",
          a: "down",
          e: "up",
        }
      : {
          w: "forward",
          s: "backward",
          a: "left",
          d: "right",
          q: "down",
          e: "up",
        };

    return commonKeys[key] || layout[key];
  }

  function isEditing(element) {
    return element instanceof Element &&
      !!element.closest(
        "input, textarea, select, button, summary, [contenteditable]"
      );
  }

  function finishMouseDrag({ commitZoom = false } = {}) {
    const drag = mouseDrag;

    if (!drag) return;

    // Effacer avant releasePointerCapture(), qui peut déclencher
    // lostpointercapture.
    mouseDrag = null;
    drag.overlay?.remove();

    if (commitZoom && drag.mode === "zoom" && getCanNavigate()) {
      const rect = canvas.getBoundingClientRect();
      const box = selectionZoom(drag.start, drag, rect);
      if (!box) {
        setStatus("Zone trop petite pour zoomer : tracez un rectangle plus grand.");
      } else if (!fitToPoints?.(selectionContains(camera, box, rect))) {
        setStatus("Aucun point 3D dans la zone tracée.");
      } else {
        requestGifCapture();
      }
    }

    if (canvas.hasPointerCapture(drag.id)) {
      canvas.releasePointerCapture(drag.id);
    }

    if (drag.moved) {
      requestGifCapture();
    }
  }

  function clearNavigation() {
    const wasMoving =
      heldButtons.size > 0 ||
      [...pressedKeys].some((key) => !!actionForKey(key));

    pressedKeys.clear();

    heldButtons.forEach((button) => {
      button.classList.remove("held");
    });

    heldButtons.clear();
    finishMouseDrag();

    clearTimeout(wheelTimer);
    wheelTimer = null;

    if (wasMoving) {
      requestGifCapture();
    }
  }

  
  function defineVertical() {
    if (!getCanDefineVertical()) {
      setStatus(
        "Définition de la verticale indisponible : attendre la fin du chargement.",
        "warning"
      );
      return;
    }

    clearNavigation();

    camera.updateMatrixWorld(true);

    // Verticale actuelle de la caméra, exprimée dans le repère monde.
    const worldQuaternion = camera.getWorldQuaternion(
      new THREE.Quaternion()
    );

    const up = new THREE.Vector3(0, 1, 0)
      .applyQuaternion(worldQuaternion)
      .normalize();

    // Enregistrer la verticale de référence.
    setSavedVerticalAxis(up);
    setPrincipalAxis(up);

    // Ne pas rappeler lookAt() : cela recalculerait l'orientation
    // de la caméra au moment même où l'on définit la référence.
    syncCamera();

    setCompassVerticalAxis?.(up);
    requestGifCapture();

    console.log("[DEFINE VERTICAL]", {
      savedVertical: getSavedVerticalAxis()?.toArray(),
      cameraScreenUp: new THREE.Vector3(0, 1, 0)
        .applyQuaternion(
          camera.getWorldQuaternion(new THREE.Quaternion())
        )
        .normalize()
        .toArray()
    });

    setStatus("Verticale de référence enregistrée.");
  }

  
  /**
   * Orbite explicite : déplace la caméra autour de target.
   * Utilisée par les boutons d’orbite encore présents.
   */
  function rotateAroundAxis(axis, angle, locked = isRotationLocked()) {
    if (!angle || axis.lengthSq() < 1e-12) return;

    const normalizedAxis = axis.clone().normalize();

    if (locked) {
      const principalAxis = getPrincipalAxis().clone().normalize();
      const alignment = Math.abs(
        normalizedAxis.dot(principalAxis)
      );

      if (alignment < 1 - 1e-8) return;
    }

    const rotation = new THREE.Quaternion()
      .setFromAxisAngle(normalizedAxis, angle);

    const offset = camera.position.clone()
      .sub(target)
      .applyQuaternion(rotation);

    camera.position.copy(target).add(offset);
    camera.up.applyQuaternion(rotation).normalize();

    camera.lookAt(target);
    camera.updateMatrixWorld(true);
  }

  /**
   * Rotation du regard sur place.
   *
   * dx et dy sont des angles en radians.
   * camera.position reste inchangée.
   * Aucun point de scène n’est sélectionné.
   */
  function orbitLook(dx, dy) {
    if (!dx && !dy) return;

    const direction = target.clone().sub(camera.position);
    const distance = direction.length();

    if (distance < 1e-12) return;

    const locked = isRotationLocked();
    const up = camera.up.clone().normalize();

    direction.normalize();

    if (dx) {
      const usePrincipalAxis = locked || hasCustomPrincipalAxis();
      const yawAxis = usePrincipalAxis
        ? getPrincipalAxis().clone().normalize()
        : new THREE.Vector3(0, 1, 0)
            .applyQuaternion(camera.quaternion)
            .normalize();

      let yawAngle = dx;

      if (usePrincipalAxis && yawAxis.dot(up) < 0) {
        yawAngle = -yawAngle;
      }

      const yaw = new THREE.Quaternion()
        .setFromAxisAngle(yawAxis, yawAngle);

      direction.applyQuaternion(yaw);
      up.applyQuaternion(yaw);
    }

    if (dy && !locked) {
      const right = new THREE.Vector3()
        .crossVectors(direction, up);

      if (right.lengthSq() > 1e-12) {
        right.normalize();

        const pitch = new THREE.Quaternion()
          .setFromAxisAngle(right, dy);

        direction.applyQuaternion(pitch);
        up.applyQuaternion(pitch);
      }
    }

    target.copy(camera.position).addScaledVector(
      direction.normalize(),
      distance
    );

    camera.up.copy(up.normalize());

    camera.lookAt(target);
    camera.updateMatrixWorld(true);
  }

  /**
   * Roulis : rotation autour de l'axe caméra → centre de vue.
   * La position de la caméra et la cible restent inchangées ; seul le vecteur haut tourne.
   */
  function rollView(angle) {
    if (!angle) return;
    const axis = target.clone().sub(camera.position);
    if (axis.lengthSq() < 1e-12) return;
    axis.normalize();
    const roll = new THREE.Quaternion().setFromAxisAngle(axis, angle);
    camera.up.applyQuaternion(roll).normalize();
    camera.lookAt(target);
    camera.updateMatrixWorld(true);
  }

  // Centre d'orbite : point le plus éloigné dans l'axe de vue, pris au début de la rotation.
  // Le centre reste sur l'axe, donc l'orientation de la vue ne change pas.
  function setOrbitCenterFromView() {
    const depth = getViewAxisDepth();
    if (depth === null) return;
    const forward = camera.getWorldDirection(new THREE.Vector3());
    target.copy(camera.position).addScaledVector(forward, depth);
    camera.lookAt(target);
    camera.updateMatrixWorld(true);
  }

  function panPixels(dx, dy, height) {
    const PAN_GAIN = 3;
    const speed = getSpeedValue() / 10;

    const distance = Math.max(
      camera.position.distanceTo(target),
      getSceneRadius() * 0.1
    );

    const unitsPerPixel =
      2 * distance *
      Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) /
      Math.max(height, 1);

    const scale = unitsPerPixel * PAN_GAIN * speed;

    const right = new THREE.Vector3(1, 0, 0)
      .applyQuaternion(camera.quaternion);

    const up = new THREE.Vector3(0, 1, 0)
      .applyQuaternion(camera.quaternion);

    const delta = right
      .multiplyScalar(-dx * scale)
      .addScaledVector(up, dy * scale);

    camera.position.add(delta);
    target.add(delta);
  }

  function orbitScene(dx, dy, forceLock = false) {
    const sensitivity = 0.005;
    const locked = forceLock || isRotationLocked();
    const usePrincipalAxis = locked || hasCustomPrincipalAxis();
    const yawAxis = usePrincipalAxis
      ? getPrincipalAxis().clone().normalize()
      : camera.up.clone().normalize();
    let yawAngle = -dx * sensitivity;
    if (usePrincipalAxis && yawAxis.dot(camera.up) < 0) yawAngle = -yawAngle;
    rotateAroundAxis(yawAxis, yawAngle, locked);
    if (locked) return;

    const direction = target.clone().sub(camera.position);
    const right = new THREE.Vector3().crossVectors(direction, camera.up);
    if (right.lengthSq() > 1e-12) {
      rotateAroundAxis(right.normalize(), -dy * sensitivity);
    }
  }

  function translate(x, y, z, distance) {
    if (!x && !y && !z) return;

    const delta = new THREE.Vector3(x, y, -z)
      .normalize()
      .applyQuaternion(camera.quaternion)
      .multiplyScalar(distance);

    camera.position.add(delta);
    target.add(delta);
  }

  function dollyToCursor(pixels) {
    // Zoom/déplacement selon le rayon passant par la souris.
    const width = Math.max(canvas.clientWidth, 1);
    const height = Math.max(canvas.clientHeight, 1);

    const ndcX = (lastPointer.x / width) * 2 - 1;
    const ndcY = -(lastPointer.y / height) * 2 + 1;

    const worldPointOnRay = new THREE.Vector3(ndcX, ndcY, 0.5)
      .unproject(camera);

    const direction = worldPointOnRay
      .sub(camera.position)
      .normalize();

    if (direction.lengthSq() < 1e-12) return;

    const speed = getSpeedValue() / 10;
    const worldStep = getSceneRadius() * 0.03 * speed;

    const delta =
      THREE.MathUtils.clamp(pixels / 100, -4, 4) * worldStep;

    // delta > 0 (wheel down) => reculer ; delta < 0 => avancer.
    const move = direction.multiplyScalar(-delta);

    camera.position.add(move);
    target.add(move);
  }

  function fitToView(sceneBox) {
    const DEBUG = true;
    const fitRatio = 0.9;

    if (!sceneBox) return;

    const isPointSet = Array.isArray(sceneBox);
    let points;

    if (isPointSet) {
      if (
        sceneBox.length !== 8 ||
        !sceneBox.every(
          point =>
            point &&
            Number.isFinite(point.x) &&
            Number.isFinite(point.y) &&
            Number.isFinite(point.z)
        )
      ) {
        return;
      }
      points = sceneBox;
    } else {
      if (
        typeof sceneBox.isEmpty !== "function" ||
        sceneBox.isEmpty()
      ) {
        return;
      }

      const { min, max } = sceneBox;

      points = [
        new THREE.Vector3(min.x, min.y, min.z),
        new THREE.Vector3(min.x, min.y, max.z),
        new THREE.Vector3(min.x, max.y, min.z),
        new THREE.Vector3(min.x, max.y, max.z),
        new THREE.Vector3(max.x, min.y, min.z),
        new THREE.Vector3(max.x, min.y, max.z),
        new THREE.Vector3(max.x, max.y, min.z),
        new THREE.Vector3(max.x, max.y, max.z),
      ];
    }

    lastSceneBox = new THREE.Box3().setFromPoints(points);

    // Conserver l'orientation actuelle de la caméra.
    const direction = camera.position.clone().sub(target);

    if (direction.lengthSq() < 1e-12) {
      direction.set(0, 0.6, 1);
    }

    direction.normalize();

    camera.up.addScaledVector(
      direction,
      -camera.up.dot(direction)
    );

    if (camera.up.lengthSq() < 1e-12) {
      camera.up.set(0, 0, 1);
      camera.up.addScaledVector(
        direction,
        -camera.up.dot(direction)
      );
    }

    camera.up.normalize();

    const forward = direction.clone().negate();

    const right = new THREE.Vector3()
      .crossVectors(forward, camera.up)
      .normalize();

    const trueUp = new THREE.Vector3()
      .crossVectors(right, forward)
      .normalize();

    if (
      right.lengthSq() < 1e-12 ||
      trueUp.lengthSq() < 1e-12
    ) {
      return;
    }

    const center = lastSceneBox.getCenter(
      new THREE.Vector3()
    );

    const vFov = THREE.MathUtils.degToRad(camera.fov);
    const tanV = Math.tan(vFov / 2);
    const tanH = tanV * camera.aspect;

    // Coordonnées des sommets dans le repère caméra,
    // relativement au centre géométrique.
    const cameraPoints = points.map(point => {
      const relative = point.clone().sub(center);

      return {
        x: relative.dot(right),
        y: relative.dot(trueUp),
        depth: relative.dot(forward),
      };
    });

    const minDepthOffset = Math.min(
      ...cameraPoints.map(point => point.depth)
    );

    // Distance minimale pour conserver tous les sommets
    // devant le plan proche de la caméra.
    let minDistance = Math.max(
      1e-3,
      camera.near * 1.01 - minDepthOffset
    );

    // Calcule les bornes projetées et le décalage
    // nécessaire pour centrer exactement leur rectangle.
    function fitAxis(axis, tan, distance) {
      const minCoordinate = Math.min(
        ...cameraPoints.map(point => point[axis])
      );

      const maxCoordinate = Math.max(
        ...cameraPoints.map(point => point[axis])
      );

      function getBounds(shift) {
        const projected = cameraPoints.map(point => {
          const depth = distance + point.depth;

          return (point[axis] - shift) / (depth * tan);
        });

        return {
          min: Math.min(...projected),
          max: Math.max(...projected),
        };
      }

      // Recherche du décalage donnant un rectangle centré.
      let low = minCoordinate;
      let high = maxCoordinate;

      for (let i = 0; i < 60; i++) {
        const shift = (low + high) * 0.5;
        const bounds = getBounds(shift);
        const projectedCenter = (bounds.min + bounds.max) * 0.5;

        if (projectedCenter > 0) {
          low = shift;
        } else {
          high = shift;
        }
      }

      const shift = (low + high) * 0.5;
      const bounds = getBounds(shift);

      return {
        shift,
        min: bounds.min,
        max: bounds.max,
        size: bounds.max - bounds.min,
      };
    }

    // Projection complète pour une distance donnée.
    function evaluateDistance(distance) {
      const horizontal = fitAxis("x", tanH, distance);
      const vertical = fitAxis("y", tanV, distance);

      return {
        distance,
        horizontal,
        vertical,
        maxSize: Math.max(
          horizontal.size,
          vertical.size
        ),
      };
    }

    // Trouver une borne supérieure qui fait tenir la ROI.
    let maxDistance = Math.max(
      camera.position.distanceTo(target),
      lastSceneBox.getSize(new THREE.Vector3()).length(),
      minDistance * 2,
      1
    );

    let result = evaluateDistance(maxDistance);

    for (let i = 0; i < 80 && result.maxSize > 2 * fitRatio; i++) {
      maxDistance *= 2;
      result = evaluateDistance(maxDistance);
    }

    if (
      !Number.isFinite(result.maxSize) ||
      result.maxSize > 2 * fitRatio
    ) {
      console.error("[FIT] Impossible de trouver une distance valide.");
      return;
    }

    // Recherche de la distance pour laquelle la plus grande
    // dimension projetée occupe exactement 90 % de la vue.
    let low = minDistance;
    let high = maxDistance;

    result = evaluateDistance(low);

    if (result.maxSize > 2 * fitRatio) {
      for (let i = 0; i < 70; i++) {
        const middle = (low + high) * 0.5;
        const candidate = evaluateDistance(middle);

        if (candidate.maxSize > 2 * fitRatio) {
          low = middle;
        } else {
          high = middle;
        }
      }

      result = evaluateDistance(high);
    }

    const fittedDistance = result.distance;
    const shiftX = result.horizontal.shift;
    const shiftY = result.vertical.shift;

    // Positionner la cible au centre réel du rectangle projeté.
    target.copy(center)
      .addScaledVector(right, shiftX)
      .addScaledVector(trueUp, shiftY);

    camera.position.copy(target)
      .addScaledVector(direction, fittedDistance);

    syncCamera();

    // Vérification avec la projection Three.js réelle.
    camera.updateMatrixWorld(true);

    const finalProjected = points.map(point =>
      point.clone().project(camera)
    );

    const finalMinX = Math.min(...finalProjected.map(p => p.x));
    const finalMaxX = Math.max(...finalProjected.map(p => p.x));
    const finalMinY = Math.min(...finalProjected.map(p => p.y));
    const finalMaxY = Math.max(...finalProjected.map(p => p.y));

    if (DEBUG) {
      console.log("[FIT DISTANCE DEBUG]", {
        fittedDistance,
        fitRatio,
        shiftX,
        shiftY,
        predictedWidth: result.horizontal.size,
        predictedHeight: result.vertical.size,
        direction: direction.toArray(),
        right: right.toArray(),
        trueUp: trueUp.toArray(),
        center: center.toArray(),
        target: target.toArray(),
      });

      console.log("[FIT SCREEN BOUNDS]", {
        minX: finalMinX,
        maxX: finalMaxX,
        minY: finalMinY,
        maxY: finalMaxY,
        widthPercent: (finalMaxX - finalMinX) * 50,
        heightPercent: (finalMaxY - finalMinY) * 50,
        leftMarginPercent: (finalMinX + 1) * 50,
        rightMarginPercent: (1 - finalMaxX) * 50,
        bottomMarginPercent: (finalMinY + 1) * 50,
        topMarginPercent: (1 - finalMaxY) * 50,
      });
    }

    requestGifCapture();
  }
  
  
  function setView(kind) {
    if (!getCanNavigate()) return;

    clearNavigation();

    if (isRotationLocked()) {
      setStatus(
        "Orientation verrouillée : seules les rotations autour " +
        `de l’axe ${getPrincipalAxisName().toUpperCase()} sont autorisées.`
      );
      return;
    }

    const axes = {
      front: new THREE.Vector3(0, 1, 0),
      top: new THREE.Vector3(0, 0, 1),
      side: new THREE.Vector3(1, 0, 0),
    };

    const up = axes[kind]?.clone();
    if (!up) return;

    const forward = target.clone().sub(camera.position);
    if (forward.lengthSq() < 1e-12) return;

    forward.normalize();

    up.addScaledVector(forward, -up.dot(forward));

    if (up.lengthSq() < 1e-12) {
      setStatus(
        "Cet axe est parallèle à la visée : impossible " +
        "de le rendre vertical sans changer la visée.",
        true
      );
      return;
    }

    camera.up.copy(up.normalize());
    syncCamera();
    requestGifCapture();

    const axis = kind === "front"
      ? "Y"
      : kind === "top"
        ? "Z"
        : "X";

    setStatus(`${axis} vertical · vue conservée.`);
  }

  

  // Vue de dessus : caméra sur l'axe principal au-dessus de la cible, nord en haut de l'écran.
  function setTopDownNorthUp() {
    if (!getCanNavigate()) return;

    clearNavigation();

    if (isRotationLocked()) {
      setStatus("Orientation verrouillée : la vue de dessus n'est pas disponible.", true);
      return;
    }

    const axis = getPrincipalAxis().clone().normalize();
    const north = northAxis(axis);
    if (!north) return;

    const offset = camera.position.clone().sub(target);
    const distance = offset.length();
    if (distance < 1e-12) return;

    const sign = offset.dot(axis) < 0 ? -1 : 1;

    camera.position.copy(target).addScaledVector(axis, sign * distance);
    camera.up.set(north.x, north.y, north.z);

    syncCamera();
    requestGifCapture();
    setStatus("Vue de dessus, nord en haut.");
  }
  
  function setAxisAlignedView() {
    if (!getCanNavigate()) return;

    clearNavigation();

    // Z = axe principal du repère courant.
    const z = getPrincipalAxis().clone().normalize();

    // X = projection de la droite actuelle de la caméra
    // dans le plan perpendiculaire à Z.
    const cameraRight = new THREE.Vector3(1, 0, 0)
      .applyQuaternion(camera.quaternion)
      .normalize();

    const x = cameraRight.clone()
      .addScaledVector(z, -cameraRight.dot(z));

    if (x.lengthSq() < 1e-12) {
      setStatus("Impossible de construire le repère : axes caméra et principal parallèles.", "warning");
      return;
    }

    x.normalize();

    // Y complète le repère orthonormé direct.
    const y = new THREE.Vector3().crossVectors(z, x).normalize();

    const distance = Math.max(
      camera.position.distanceTo(target),
      getSceneRadius() * 0.1
    );

    // Vue suivant -X : Z en haut et Y à droite.
    camera.up.copy(z);
    camera.position.copy(target).addScaledVector(x, distance);

    syncCamera();
    requestGifCapture();

    setStatus("Vue alignée sur le repère principal : Z en haut, X en profondeur, Y à droite.");
  }

  // Angle du nord à l'écran (0 = haut), pour l'aiguille de la boussole.
  function getNorthScreenAngle() {
    const north = northAxis(getPrincipalAxis().clone().normalize());
    if (!north) return 0;
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(camera.quaternion);
    const up = new THREE.Vector3(0, 1, 0).applyQuaternion(camera.quaternion);
    return northScreenAngleDeg(north, right, up);
  }

  // Glisser sur la boussole : rotation autour de l'axe principal (0,01 rad par pixel).
  function yawFromCompass(dx) {
    if (!getCanNavigate() || !dx) return;
    rotateAroundAxis(getPrincipalAxis().clone().normalize(), -dx * 0.01);
    syncCamera();
    requestGifCapture();
  }

  function recenterTarget(center = getSceneCenter()) {
    if (!getCanNavigate()) return;

    clearNavigation();

    const offset = camera.position.clone().sub(target);

    target.copy(center);
    camera.position.copy(target).add(offset);

    syncCamera();
    requestGifCapture();
  }

  function installMouseControls() {
    if (mouseControlsInstalled) return;
    mouseControlsInstalled = true;

    canvas.style.touchAction = "none";

    canvas.addEventListener("contextmenu", (event) => {
      event.preventDefault();
    });

    canvas.addEventListener("pointerdown", (event) => {
      lastPointer.x = event.clientX;
      lastPointer.y = event.clientY;

      // Un keyup perdu (capture d'écran, Alt/Shift) laisse Shift coincé.
      if (!event.shiftKey) pressedKeys.delete("shift");

      if (!getCanNavigate()) return;

      // Un glissement resté ouvert (relâchement non reçu) bloquerait
      // tous les suivants : on le termine avant d’en démarrer un nouveau.
      if (mouseDrag) finishMouseDrag();

      // Priorité aux mesures : ne pas prévenir l’événement,
      // flouter un champ ou capturer le pointeur.
      if (event.metaKey || event.shiftKey) return;

      // Alt + clic gauche : pivot sous le clic, puis rotation autour de l'axe principal.
      const centerOrbit =
        event.altKey && event.button === 0 && !event.ctrlKey;
      // Alt + clic droit : roulis autour de l'axe caméra → centre de vue.
      const roll = event.altKey && event.button === 2 && !event.ctrlKey;

      if (event.altKey && !centerOrbit && !roll) return;

      let mode = null;

      if (centerOrbit) {
        mode = "centerOrbit";
      } else if (event.button === 0 && event.ctrlKey) {
        mode = "zoom";
      } else if (event.button === 2 && event.ctrlKey) {
        mode = "look";
      } else if (roll) {
        mode = "roll";
        setStatus("Rotation de la vue autour de l'axe caméra → centre (Alt + clic droit).");
      } else if (
        event.button === lookBinding.button &&
        (!lookBinding.modifier || event[lookBinding.modifier])
      ) {
        mode = "orbit";
      } else if (event.button === 2 || event.button === 1) {
        mode = "pan";
      }

      if (!mode) return;

      event.preventDefault();
      clearNavigation();

      if (document.activeElement instanceof HTMLElement) {
        document.activeElement.blur();
      }

      mouseDrag = {
        id: event.pointerId,
        button: event.button,
        mode,
        requiresControl: mode === "look",
        x: event.clientX,
        y: event.clientY,
        downX: event.clientX,
        downY: event.clientY,
        moved: false,
      };
      if (mode === "centerOrbit") {
        // La rotation attend le pivot résolu sous le clic (splat, LiDAR, COLMAP ou vecteur).
        const drag = mouseDrag;
        drag.pivotReady = false;
        Promise.resolve(selectPivotAt(event.clientX, event.clientY))
          .catch(() => false)
          .finally(() => {
            drag.pivotReady = true;
          });
      }
      if (mode === "zoom") {
        mouseDrag.start = { x: event.clientX, y: event.clientY };
        const overlay = document.createElement("div");
        overlay.className = "zoom-selection";
        overlay.style.left = `${event.clientX}px`;
        overlay.style.top = `${event.clientY}px`;
        document.body.appendChild(overlay);
        mouseDrag.overlay = overlay;
      }

      canvas.setPointerCapture(event.pointerId);
    });

    canvas.addEventListener("pointermove", (event) => {
      lastPointer.x = event.clientX;
      lastPointer.y = event.clientY;

      const drag = mouseDrag;

      if (!drag || drag.id !== event.pointerId) return;

      const buttonMask = drag.button === 0
        ? 1
        : drag.button === 1
          ? 4
          : 2;

      // Le zoom ne s’arrête que si plus aucun bouton n’est enfoncé :
      // un état de bouton différent (trackpad, émulation) ne doit pas
      // annuler la sélection avant le relâchement.
      const buttonReleased = drag.mode === "zoom"
        ? event.buttons === 0
        : !(event.buttons & buttonMask);

      if (
        buttonReleased ||
        !getCanNavigate() ||
        event.shiftKey ||
        (event.altKey && drag.mode !== "centerOrbit" && drag.mode !== "roll") ||
        event.metaKey ||
        (drag.requiresControl && !event.ctrlKey) ||
        (
          drag.mode === "orbit" &&
          lookBinding.modifier &&
          !event[lookBinding.modifier]
        )
      ) {
        finishMouseDrag();
        return;
      }

      event.preventDefault();

      const dx = event.clientX - drag.x;
      const dy = event.clientY - drag.y;

      drag.x = event.clientX;
      drag.y = event.clientY;

      if (!dx && !dy) return;

      drag.moved = true;

      if (drag.mode === "zoom") {
        const box = selectionZoom(drag.start, drag, canvas.getBoundingClientRect());
        Object.assign(drag.overlay.style, {
          left: `${box?.left ?? drag.start.x}px`,
          top: `${box?.top ?? drag.start.y}px`,
          width: `${box?.width ?? 0}px`,
          height: `${box?.height ?? 0}px`,
        });
        return;
      } else if (drag.mode === "centerOrbit") {
        if (drag.pivotReady) orbitScene(dx, dy, true);
      } else if (drag.mode === "orbit") {
        if (!drag.orbitCenterSet) {
          drag.orbitCenterSet = true;
          setOrbitCenterFromView();
        }
        orbitScene(dx, dy);
      } else if (drag.mode === "look") {
        orbitLook(-dx * 0.005, -dy * 0.005);
      } else if (drag.mode === "roll") {
        rollView(dx * 0.005);
      } else {
        navigateWithCollision(() => {
          panPixels(dx, dy, canvas.clientHeight);
        }, true);
      }

      syncCamera();
      requestGifCapture();
    });

    const release = (event) => {
      if (mouseDrag?.id !== event.pointerId) return;
      if (mouseDrag.mode === "zoom" && event.type === "pointerup") {
        mouseDrag.x = event.clientX;
        mouseDrag.y = event.clientY;
      }
      // Clic gauche simple (sans glisser, sans modificateur) : sélection d'une image de frustum.
      // Seuil en distance depuis le point de pression : un clic réel dérive de quelques pixels.
      const travel = Math.hypot(event.clientX - mouseDrag.downX, event.clientY - mouseDrag.downY);
      const isPlainClick =
        event.type === "pointerup" &&
        mouseDrag.mode === "orbit" &&
        mouseDrag.button === 0 &&
        travel < 4 &&
        !event.altKey && !event.ctrlKey && !event.shiftKey && !event.metaKey;
      if (isPlainClick) pickImageAt?.(event.clientX, event.clientY);
      else if (event.type === "pointerup" && mouseDrag.button === 0 && travel >= 4) {
        console.log(`[images] clic ignoré : glissement de ${travel.toFixed(1)} px (seuil 4 px)`);
      }
      finishMouseDrag({ commitZoom: event.type === "pointerup" });
    };

    [
      "pointerup",
      "pointercancel",
      "lostpointercapture",
    ].forEach((type) => {
      canvas.addEventListener(type, release);
    });

    canvas.addEventListener("wheel", (event) => {
      lastPointer.x = event.clientX;
      lastPointer.y = event.clientY;

      if (!getCanNavigate()) return;

      // Laisser Ctrl + molette au navigateur.
      if (event.ctrlKey || event.metaKey || event.altKey) return;

      event.preventDefault();

      const pixels = event.deltaMode === 1
        ? event.deltaY * 16
        : event.deltaMode === 2
          ? event.deltaY * canvas.clientHeight
          : event.deltaY;

      navigateWithCollision(() => {
        dollyToCursor(pixels);
      }, true);

      syncCamera();
      requestGifCapture();

      clearTimeout(wheelTimer);

      wheelTimer = setTimeout(() => {
        wheelTimer = null;
        requestGifCapture();
      }, 250);
    }, { passive: false });
  }

  function installHeldButtons() {
    if (heldButtonsInstalled) return;
    heldButtonsInstalled = true;

    // Les deux anciennes grilles peuvent être absentes du HTML.
    // Seuls les boutons réellement présents sont raccordés.
    document.querySelectorAll("[data-hold]").forEach((button) => {
      function end(key) {
        if (!heldButtons.delete(key)) return;

        if (![...heldButtons.values()].includes(button)) {
          button.classList.remove("held");
        }

        requestGifCapture();
      }

      async function begin(key) {
        if (
          button.disabled ||
          !getCanNavigate() ||
          heldButtons.has(key)
        ) {
          return;
        }

        heldButtons.set(key, button);
        button.classList.add("held");

        if (
          button.dataset.hold === "orbitPrincipalPositive" ||
          button.dataset.hold === "orbitPrincipalNegative"
        ) {
          try {
            const selected = await selectPointInView(key, button);

            if (!selected && heldButtons.get(key) === button) {
              end(key);
            }
          } catch (error) {
            end(key);
            console.error("Sélection du pivot :", error);

            setStatus(
              `Sélection impossible : ${error?.message || error}`,
              true
            );
          }
        }
      }

      button.addEventListener("pointerdown", (event) => {
        if (
          event.button !== 0 ||
          button.disabled ||
          !getCanNavigate()
        ) {
          return;
        }

        event.preventDefault();

        button.focus({ preventScroll: true });
        button.setPointerCapture(event.pointerId);

        void begin(event.pointerId);
      });

      [
        "pointerup",
        "pointercancel",
        "lostpointercapture",
      ].forEach((type) => {
        button.addEventListener(type, (event) => {
          end(event.pointerId);
        });
      });

      button.addEventListener("keydown", (event) => {
        if (!["Enter", " "].includes(event.key)) return;

        event.preventDefault();

        if (!event.repeat) {
          void begin(button);
        }
      });

      button.addEventListener("keyup", (event) => {
        if (!["Enter", " "].includes(event.key)) return;

        event.preventDefault();
        end(button);
      });

      button.addEventListener("blur", () => end(button));
    });
  }

  function installKeyboard() {
    if (keyboardInstalled) return;
    keyboardInstalled = true;

    window.addEventListener("keydown", (event) => {
      if (
        event.defaultPrevented ||
        event.isComposing ||
        !getCanNavigate() ||
        isEditing(event.target)
      ) {
        return;
      }

      if (event.ctrlKey || event.metaKey || event.altKey) {
        // Éviter de laisser un déplacement actif pendant
        // l’utilisation d’un raccourci système ou de Ctrl + glisser.
        const wasMoving = [...pressedKeys].some(
          (key) => !!actionForKey(key)
        );

        pressedKeys.clear();

        if (wasMoving) requestGifCapture();

        return;
      }

      const key = event.key.toLowerCase();

      if (key === "r") {
        event.preventDefault();

        const box = getSceneBox?.() ?? lastSceneBox;
        if (!event.repeat && box && !box.isEmpty()) {
          clearNavigation();
          fitToView(box);
        }

        return;
      }

      if (actionForKey(key) || key === "shift") {
        event.preventDefault();
        pressedKeys.add(key);
      }
    });

    window.addEventListener("keyup", (event) => {
      const key = event.key.toLowerCase();

      const moving =
        pressedKeys.has(key) && !!actionForKey(key);

      pressedKeys.delete(key);

      // Arrêter le geste dès le relâchement du modificateur éventuel,
      // même si la souris ne bouge pas ensuite.
      if (
        (mouseDrag?.requiresControl && !event.ctrlKey) ||
        (
          mouseDrag?.mode === "orbit" &&
          lookBinding.modifier &&
          !event[lookBinding.modifier]
        )
      ) {
        finishMouseDrag();
      }

      if (moving) {
        requestGifCapture();
      }
    });

    window.addEventListener("blur", clearNavigation);

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearNavigation();
      }
    });

    // Ne pas continuer à avancer quand on entre dans un champ
    // ou qu’on prend le focus sur une commande du panneau.
    document.addEventListener("focusin", (event) => {
      if (isEditing(event.target)) {
        clearNavigation();
      }
    });
  }

  const AUTO_ORBIT_SECONDS = 30;
  let autoOrbit = false;

  // Tour complet en 30 s autour de l'axe principal, centré sur la vue courante.
  function setAutoOrbit(enabled) {
    autoOrbit = Boolean(enabled);
    if (autoOrbit) recenterTarget();
  }

  function stepAutoOrbit(deltaTime) {
    const angle = (2 * Math.PI * Math.min(deltaTime, 0.25)) / AUTO_ORBIT_SECONDS;
    // Pas d'anticollision : un blocage figerait la rotation.
    navigateWithCollision(() => {
      rotateAroundAxis(getPrincipalAxis(), angle, false);
    }, false);
    syncCamera();
    requestGifCapture();
  }

  function frame(deltaTime) {
    if (!getCanNavigate() || document.hidden) return;
    if (autoOrbit) stepAutoOrbit(deltaTime);

    const dt = Math.min(deltaTime, 0.05);
    const actions = new Set();

    heldButtons.forEach((button) => {
      actions.add(button.dataset.hold);
    });

    pressedKeys.forEach((key) => {
      const action = actionForKey(key);

      if (action) {
        actions.add(action);
      }
    });

    if (!actions.size) return;

    const axis = (positive, negative) =>
      Number(actions.has(positive)) -
      Number(actions.has(negative));

    const amount =
      dt *
      getSpeedValue() / 10 *
      (pressedKeys.has("shift") ? 3 : 1);

    navigateWithCollision(() => {
      // Compatibilité avec d’éventuels anciens boutons data-hold.
      // Les flèches clavier ne produisent plus ces actions.
      orbitLook(
        axis("orbitLeft", "orbitRight") * amount,
        axis("orbitDown", "orbitUp") * amount
      );

      const principalDirection = axis(
        "orbitPrincipalPositive",
        "orbitPrincipalNegative"
      );

      if (principalDirection) {
        rotateAroundAxis(
          getPrincipalAxis(),
          principalDirection * amount
        );
      }

      translate(
        axis("right", "left"),
        axis("up", "down"),
        axis("forward", "backward"),
        getSceneRadius() * amount * 0.6
      );
    }, true);

    syncCamera();
    requestGifCapture();
  }

  return {
    pressedKeys,
    heldButtons,
    clearNavigation,
    defineVertical,
    installMouseControls,
    installHeldButtons,
    installKeyboard,
    rotateAroundAxis,
    orbitLook,
    panPixels,
    translate,
    dollyToCursor,
    fitToView,
    setView,
    setTopDownNorthUp,
    setAxisAlignedView,
    getNorthScreenAngle,
    yawFromCompass,    recenterTarget,
    setAutoOrbit,
    isAutoOrbit: () => autoOrbit,
    frame,
  };
}
