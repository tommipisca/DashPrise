/* The devices module's 3D office.
 *
 * This file is a PROGRESSIVE ENHANCEMENT and nothing more. The module's real
 * interface is the server-rendered drawer in _device_drawer.html: it works
 * with JavaScript off, its filters are applied by the server, and it is what
 * keyboards and screen readers use. The <canvas> here is aria-hidden precisely
 * because a WebGL scene cannot be made navigable by assistive technology, and
 * pretending otherwise would be worse than admitting it. If anything below
 * fails the page must fall back to that list rather than break — hence the
 * try/catch around initialisation and the container staying `hidden` until a
 * renderer actually exists.
 *
 * The geometry is built procedurally from the JSON the server embeds in
 * #office-scene-data (see scene_payload() in app/devices.py). There is no
 * .glb: moving a wall is a number change in the seed, not a re-export.
 *
 * Kept out of app.js deliberately — app.js loads on every page and has nothing
 * to do with 3D.
 */

import * as THREE from './vendor/three.module.js';
import { OrbitControls } from './vendor/OrbitControls.js';

/* Vertical distance between storeys, in metres. Deliberately far larger than
 * any room's real height: this is an EXPLODED view. With realistic spacing the
 * two storeys read as one sprawling floor plan (they overlap in plan, so the
 * upper one just looks like more rooms next door), and you cannot see into
 * either. Legibility beats dimensional accuracy here — the scene is a map, not
 * a survey. */
const FLOOR_SPACING = 9.0;

/* Devices are drawn larger than life. At true scale a printer is roughly
 * 0.5 m in a 23 m building — a handful of pixels, unreadable and almost
 * unclickable. Everything is scaled by DEVICE_SCALE so the shapes stay in
 * proportion to EACH OTHER (a plotter still dwarfs an access point) while
 * being big enough to see and hit. Same reasoning as an oversized map pin.
 */
const DEVICE_SCALE = 2.2;

/* Silhouette per device kind, in metres [width, height, depth]. Never the only
 * signal — the drawer row and the detail page both carry a text label — but it
 * makes the scene readable at a glance. */
const KIND_GEOMETRY = {
  printer: [0.55, 0.45, 0.5],
  mfp: [0.65, 1.1, 0.65],
  scanner: [0.55, 0.25, 0.4],
  plotter: [1.8, 1.1, 0.55],
  display: [1.6, 0.9, 0.08],
  projector: [0.35, 0.22, 0.3],
  network: [0.32, 0.12, 0.32],
  other: [0.45, 0.45, 0.45],
};

let renderer;
let scene;
let camera;
let controls;
let colors;
let roomGroups = [];
const deviceMeshes = new Map(); // device id (string) -> mesh
let selectedFloor = null;

const container = document.getElementById('office-scene');
const canvas = document.getElementById('office-canvas');
const dataEl = document.getElementById('office-scene-data');

/* Live status. Wired up FIRST and independently of the scene: the drawer is
 * the accessible interface, so a browser with no WebGL must still see devices
 * change state. connectDevicesSocket() therefore never touches the scene
 * directly — it goes through window.DashPriseScene, which simply isn't there
 * when the scene failed to start. */
connectDevicesSocket();

if (container && canvas && dataEl) {
  try {
    init(JSON.parse(dataEl.textContent));
  } catch (error) {
    // Leave the container hidden. The drawer below is the whole module, so
    // there is nothing to apologise for on the page itself.
    console.warn('3D office unavailable — falling back to the device list.', error);
  }
}

/* --- colours ------------------------------------------------------------ */
/* Read from the SAME CSS custom properties as the rest of the app, so light /
 * dark and the theme toggle apply in here too. */

function token(name, fallback) {
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
  return new THREE.Color(value || fallback);
}

function palette() {
  return {
    background: token('--color-bg', '#eef1f6'),
    slab: token('--color-surface-2', '#f5f7fb'),
    wall: token('--color-border-strong', '#c3cddd'),
    label: token('--color-text', '#0f1626'),
    online: token('--color-healthy', '#1c854a'),
    attention: token('--color-warning', '#8a6300'),
    error: token('--color-alarm', '#c62f37'),
    offline: token('--color-text-muted', '#566079'),
  };
}

/* --- setup -------------------------------------------------------------- */

function init(data) {
  colors = palette();

  scene = new THREE.Scene();
  scene.background = colors.background;

  renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));

  camera = new THREE.PerspectiveCamera(48, 1, 0.1, 500);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  // Clamp the polar angle so the camera can never drop below the ground and
  // look at the building from underneath, which is disorienting and shows
  // nothing useful.
  controls.maxPolarAngle = Math.PI / 2.15;
  controls.minDistance = 5;
  controls.maxDistance = 90;

  scene.add(new THREE.AmbientLight(0xffffff, 0.8));
  const key = new THREE.DirectionalLight(0xffffff, 0.75);
  key.position.set(14, 24, 10);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xffffff, 0.25);
  fill.position.set(-12, 10, -8);
  scene.add(fill);

  buildRooms(data.rooms);
  buildDevices(data.devices);
  frameBuilding(data.rooms);

  container.hidden = false;
  resize();
  window.addEventListener('resize', resize);

  renderer.domElement.addEventListener('click', onClick);
  renderer.domElement.addEventListener('pointermove', onHover);

  wireDrawer();
  wireTheme();

  renderer.setAnimationLoop(() => {
    controls.update();
    renderer.render(scene, camera);
  });
}

function resize() {
  const width = container.clientWidth;
  if (!width) {
    return;
  }
  const height = Math.max(320, Math.min(Math.round(width * 0.6), 620));
  renderer.setSize(width, height, false);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
}

/* --- geometry ------------------------------------------------------------ */

/* A room is a floor slab plus four LOW walls. Low on purpose: full-height
 * walls would box the interior in and hide exactly the thing the scene exists
 * to show. */
function buildRooms(rooms) {
  const WALL_HEIGHT = 1.0;
  const WALL_THICKNESS = 0.14;
  const slabMaterial = new THREE.MeshLambertMaterial({ color: colors.slab });
  const wallMaterial = new THREE.MeshLambertMaterial({ color: colors.wall });

  roomGroups = rooms.map((room) => {
    const group = new THREE.Group();
    group.userData.floor = room.floor;
    const y = room.floor * FLOOR_SPACING;

    const slab = new THREE.Mesh(
      new THREE.BoxGeometry(room.width, 0.12, room.depth),
      slabMaterial,
    );
    slab.position.set(room.x + room.width / 2, y, room.z + room.depth / 2);
    group.add(slab);

    // [width along x, depth along z, centre x, centre z]
    const walls = [
      [room.width, WALL_THICKNESS, room.x + room.width / 2, room.z],
      [room.width, WALL_THICKNESS, room.x + room.width / 2, room.z + room.depth],
      [WALL_THICKNESS, room.depth, room.x, room.z + room.depth / 2],
      [WALL_THICKNESS, room.depth, room.x + room.width, room.z + room.depth / 2],
    ];
    walls.forEach(([w, d, cx, cz]) => {
      const wall = new THREE.Mesh(
        new THREE.BoxGeometry(w, WALL_HEIGHT, d),
        wallMaterial,
      );
      wall.position.set(cx, y + WALL_HEIGHT / 2, cz);
      group.add(wall);
    });

    group.add(roomLabel(room, y + WALL_HEIGHT + 0.7));
    scene.add(group);
    return group;
  });
}

/* Room names as canvas sprites: cheap, always camera-facing, and they scale
 * with distance so the scene doesn't become a wall of text when zoomed out. */
function paintLabel(labelCanvas, text) {
  const ctx = labelCanvas.getContext('2d');
  ctx.clearRect(0, 0, labelCanvas.width, labelCanvas.height);
  ctx.font = '700 64px ui-monospace, "SF Mono", Menlo, Consolas, monospace';
  ctx.fillStyle = `#${colors.label.getHexString()}`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, labelCanvas.width / 2, labelCanvas.height / 2);
}

function roomLabel(room, y) {
  const labelCanvas = document.createElement('canvas');
  labelCanvas.width = 640;
  labelCanvas.height = 128;
  paintLabel(labelCanvas, room.name);

  const sprite = new THREE.Sprite(
    new THREE.SpriteMaterial({
      map: new THREE.CanvasTexture(labelCanvas),
      // Labels stay legible even when a wall is in front of them; they are
      // wayfinding, not part of the model.
      depthTest: false,
      transparent: true,
    }),
  );
  sprite.scale.set(7.0, 1.75, 1);
  sprite.position.set(room.x + room.width / 2, y, room.z + room.depth / 2);
  // Kept so the label can be REPAINTED when the theme flips: the text is
  // baked into a texture, so recolouring materials alone would leave dark
  // room names sitting on a dark scene (caught by the smoke screenshots).
  sprite.userData.floor = room.floor;
  sprite.userData.labelCanvas = labelCanvas;
  sprite.userData.labelText = room.name;
  return sprite;
}

function buildDevices(devices) {
  devices.forEach((device) => {
    const [rawW, rawH, rawD] = KIND_GEOMETRY[device.kind] || KIND_GEOMETRY.other;
    const [w, h, d] = [rawW * DEVICE_SCALE, rawH * DEVICE_SCALE, rawD * DEVICE_SCALE];
    const mesh = new THREE.Mesh(
      new THREE.BoxGeometry(w, h, d),
      new THREE.MeshLambertMaterial({ color: colors[device.status] || colors.offline }),
    );
    mesh.position.set(
      device.x,
      device.floor * FLOOR_SPACING + device.y + h / 2,
      device.z,
    );
    mesh.userData = {
      deviceId: String(device.id),
      floor: device.floor,
      status: device.status,
      baseScale: 1,
    };
    scene.add(mesh);
    deviceMeshes.set(String(device.id), mesh);
  });
}

/* Point the camera at the whole building on first load, sized from the actual
 * footprint rather than hardcoded numbers — so re-seeding a bigger office
 * still frames correctly. */
function frameBuilding(rooms) {
  if (!rooms.length) {
    return;
  }
  const maxX = Math.max(...rooms.map((r) => r.x + r.width));
  const maxZ = Math.max(...rooms.map((r) => r.z + r.depth));
  const maxFloor = Math.max(...rooms.map((r) => r.floor));
  const centre = new THREE.Vector3(
    maxX / 2,
    (maxFloor * FLOOR_SPACING) / 2,
    maxZ / 2,
  );
  const span = Math.max(maxX, maxZ);
  camera.position.set(centre.x + span * 0.55, centre.y + span * 0.7, centre.z + span * 0.9);
  controls.target.copy(centre);
  controls.update();
}

/* --- picking ------------------------------------------------------------- */

const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();

function pick(event) {
  const rect = renderer.domElement.getBoundingClientRect();
  pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1;
  pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(pointer, camera);
  const visible = [...deviceMeshes.values()].filter((mesh) => mesh.visible);
  const hits = raycaster.intersectObjects(visible, false);
  return hits.length ? hits[0].object : null;
}

function onClick(event) {
  const mesh = pick(event);
  if (!mesh) {
    return;
  }
  // Clicking a device in the scene does exactly what clicking its row in the
  // drawer does. One behaviour, one destination — not two parallel ones that
  // can drift apart.
  const link = document.querySelector(
    `.device-row-wrap[data-device-id="${mesh.userData.deviceId}"] .device-row`,
  );
  if (link) {
    link.click();
  }
}

let hovered = null;

function onHover(event) {
  const mesh = pick(event);
  if (hovered === mesh) {
    return;
  }
  if (hovered) {
    hovered.scale.setScalar(1);
  }
  hovered = mesh;
  if (hovered) {
    hovered.scale.setScalar(1.18);
  }
  renderer.domElement.style.cursor = hovered ? 'pointer' : '';
}

/* --- drawer <-> scene linking -------------------------------------------- */

function wireDrawer() {
  document.querySelectorAll('.device-row-wrap').forEach((row) => {
    const id = row.dataset.deviceId;
    row.addEventListener('mouseenter', () => emphasise(id, true));
    row.addEventListener('mouseleave', () => emphasise(id, false));
    // focusin, not just hover: someone tabbing the list should see the scene
    // follow along even though they never touch the canvas.
    row.addEventListener('focusin', () => focusDevice(id));
  });

  const floorFilter = document.getElementById('device-floor-filter');
  if (floorFilter) {
    // The server already filtered the LIST by floor on page load; this keeps
    // the SCENE in step when the value changes without a round trip.
    applyFloor(floorFilter.value);
    floorFilter.addEventListener('change', () => applyFloor(floorFilter.value));
  }
}

function applyFloor(value) {
  selectedFloor = value === '' ? null : Number(value);
  const visible = (floor) => selectedFloor === null || floor === selectedFloor;
  roomGroups.forEach((group) => {
    group.visible = visible(group.userData.floor);
  });
  deviceMeshes.forEach((mesh) => {
    mesh.visible = visible(mesh.userData.floor);
  });
}

function emphasise(deviceId, on) {
  const mesh = deviceMeshes.get(String(deviceId));
  if (mesh) {
    mesh.scale.setScalar(on ? 1.25 : 1);
  }
}

const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

function focusDevice(deviceId) {
  const mesh = deviceMeshes.get(String(deviceId));
  if (!mesh) {
    return;
  }
  emphasise(deviceId, true);
  document.querySelectorAll('.device-row-wrap.is-focused')
    .forEach((el) => el.classList.remove('is-focused'));
  const row = document.querySelector(`.device-row-wrap[data-device-id="${deviceId}"]`);
  if (row) {
    row.classList.add('is-focused');
  }

  if (reduceMotion.matches) {
    controls.target.copy(mesh.position);
    controls.update();
    return;
  }
  const from = controls.target.clone();
  const start = performance.now();
  const step = (now) => {
    const k = Math.min((now - start) / 450, 1);
    controls.target.lerpVectors(from, mesh.position, k);
    controls.update();
    if (k < 1) {
      requestAnimationFrame(step);
    }
  };
  requestAnimationFrame(step);
}

/* --- theme --------------------------------------------------------------- */

function wireTheme() {
  const repaint = () => {
    colors = palette();
    scene.background = colors.background;
    roomGroups.forEach((group) => {
      group.children.forEach((child) => {
        if (child.isMesh) {
          // The slab is the flat box; everything else in the group is a wall.
          const isSlab = child.geometry.parameters.height < 0.2;
          child.material.color = isSlab ? colors.slab : colors.wall;
        } else if (child.isSprite && child.userData.labelCanvas) {
          paintLabel(child.userData.labelCanvas, child.userData.labelText);
          child.material.map.needsUpdate = true;
        }
      });
    });
    deviceMeshes.forEach((mesh) => {
      mesh.material.color = colors[mesh.userData.status] || colors.offline;
    });
  };
  // The server stamps data-theme on <html> from the theme cookie, and the
  // toggle flips it live — watch both that and the OS preference.
  new MutationObserver(repaint).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-theme'],
  });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', repaint);
}

/* --- public surface ------------------------------------------------------ */
/* The live-status handler calls these; nothing else should reach into the
 * scene from outside this module. */

window.DashPriseScene = {
  setStatus(deviceId, status) {
    const mesh = deviceMeshes.get(String(deviceId));
    if (!mesh) {
      return;
    }
    mesh.userData.status = status;
    mesh.material.color = colors[status] || colors.offline;
  },
  focus: focusDevice,
};

/* --- live status --------------------------------------------------------- */

function connectDevicesSocket() {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const socket = new WebSocket(`${protocol}//${location.host}/ws/devices`);

  socket.addEventListener('message', (event) => {
    const update = JSON.parse(event.data);
    // The facility feed shares this ConnectionManager (see ws.py) — ignore
    // anything that isn't a device update rather than misreading it.
    if (update.type !== 'device_update') {
      return;
    }
    if (window.DashPriseScene) {
      window.DashPriseScene.setStatus(update.device_id, update.status);
    }
    updateDrawerRow(update.device_id, update.status);
  });

  socket.addEventListener('close', () => {
    // Same deliberately unsophisticated recovery as the facility socket in
    // app.js: try again shortly rather than going silently stale after a dev
    // server reload or a laptop waking from sleep.
    window.setTimeout(connectDevicesSocket, 5000);
  });
}

/* Keep the drawer row — the accessible interface — in step with the scene.
 * The status TEXT is rewritten, not just the dot: a live update that only
 * repainted a colour would be invisible to a screen reader user, and status is
 * never carried by colour alone anywhere else in this app either. */
function updateDrawerRow(deviceId, status) {
  const row = document.querySelector(`.device-row-wrap[data-device-id="${deviceId}"]`);
  if (!row) {
    return;
  }
  row.dataset.status = status;
  const pill = row.querySelector('.status-pill');
  if (!pill) {
    return;
  }
  const label = (window.I18N || {})[`devices.status.${status}`] || status;
  pill.innerHTML = '';
  const dot = document.createElement('span');
  dot.className = `status-dot status-${status}`;
  dot.setAttribute('aria-hidden', 'true');
  pill.appendChild(dot);
  // textContent, not innerHTML: the label comes from the catalog, but building
  // markup out of data is a habit worth not having.
  pill.appendChild(document.createTextNode(` ${label}`));
}
