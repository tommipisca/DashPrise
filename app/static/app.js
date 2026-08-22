/**
 * DashPrise front-end: the facility status module.
 *
 * Handles both dashboard variants that touch it:
 *  - manager: a clickable region map + a full facility list
 *  - field_worker: a list of only the sites that need attention, each
 *    with a "take ownership" action
 *
 * Data flow: GET /api/facilities once on load for the current
 * snapshot, then a WebSocket connection to /ws/facilities pushes
 * incremental updates for the rest of the page's life (see
 * app/simulation.py on the server side for where those updates come
 * from — always simulated, never a real monitoring feed). Acknowledging
 * an alarm is a normal HTML form POST under the hood — this file
 * intercepts it with fetch() for a snappier feel, but falls back to a
 * full page reload if that fails or JavaScript is off, same
 * progressive-enhancement approach used in PaperSieve.
 */

// Maps each status value to its translation key, resolved at render time via
// t() against the catalog injected as window.I18N (see base.html). Keys
// rather than literal text, so the labels follow the selected language.
const STATUS_LABEL_KEY = {
  healthy: "status.healthy",
  warning: "status.warning",
  alarm: "status.alarm_unattended",
  alarm_acknowledged: "status.alarm_being_handled",
};

// Both "warning" and "alarm_acknowledged" render with the same colour
// (amber): both mean "needs attention, but someone already knows",
// as opposed to "alarm" (needs attention, nobody's on it yet). The
// text label always accompanies the colour (see STATUS_LABEL_KEY above),
// so nothing here depends on colour alone to be understood.
const STATUS_VISUAL_CLASS = {
  healthy: "status-healthy",
  warning: "status-warning",
  alarm_acknowledged: "status-warning",
  alarm: "status-alarm",
};

// For picking a region's "worst" status to colour its map tile.
const STATUS_SEVERITY = {
  healthy: 0,
  warning: 1,
  alarm_acknowledged: 1,
  alarm: 2,
};

// Short status-label key for the map's per-region tooltip/aria-label —
// terser than the facility-list labels. Indexed by the numeric worst-
// severity a region rolls up to (see STATUS_SEVERITY); resolved via t().
const SEVERITY_LABEL_KEY = ["severity.healthy", "severity.warning", "severity.alarm"];

// The CSS class that colours a region's map shape, indexed by that same
// numeric worst-severity — parallel to SEVERITY_LABEL_KEY, so the two stay
// in step and neither needs an inline 0/1/2 conditional at the call site.
const SEVERITY_VISUAL_CLASS = ["status-healthy", "status-warning", "status-alarm"];

// Client-side mirror of the server's translate() (app/i18n.py). The current
// locale's catalog is injected as window.I18N by base.html, so both sides
// translate the same keys. Supports {placeholder} interpolation and, for a
// {one, other} catalog value, plural selection via params.count.
function t(key, params = {}) {
  const catalog = window.I18N || {};
  let value = Object.prototype.hasOwnProperty.call(catalog, key) ? catalog[key] : key;
  if (value && typeof value === "object") {
    value = (params.count === 1 ? value.one : value.other) ?? value.other ?? key;
  }
  return String(value).replace(/\{(\w+)\}/g, (match, name) =>
    (params[name] != null ? params[name] : match)
  );
}

// --- Map zoom + site markers ------------------------------------------------
//
// Clicking a region zooms the map to it and plots its sites at their real
// geographic positions. The positions arrive from the server as map_x/map_y,
// already projected (app/geo.py): the projection constants were calibrated
// against this specific SVG, and keeping a second copy of them here in
// JavaScript would be a silent-drift hazard for no benefit.

// The SVG's own viewBox, i.e. "all of Italy". Must match _italy_map.html.
const MAP_BASE_VIEWBOX = { x: 0, y: 0, width: 610, height: 793 };

// Breathing room around a zoomed region, as a fraction of its bounding box,
// so its border isn't flush against the edge of the frame.
const ZOOM_PADDING_RATIO = 0.16;
const ZOOM_DURATION_MS = 420;

// Marker sizes in *screen* pixels. They're converted to user units against
// the current zoom every time the viewBox changes, so a dot stays the same
// size on screen however far in the map is zoomed — the alternative (fixed
// user units) makes markers balloon as you zoom in.
const MARKER_DOT_PX = 6;
const MARKER_HALO_PX = 10;
const MARKER_HIT_PX = 13; // invisible, generous click/tap target

let facilities = [];
let activeRegionFilter = null;
// The region the map is currently zoomed into, or null for all of Italy.
// Kept separate from activeRegionFilter even though they move together
// today: one is "what the list is filtered to", the other is "what the
// camera is looking at", and only the second one has markers hanging off it.
let zoomedRegion = null;
let mapSvg = null;
let markerLayer = null;
let currentViewBox = { ...MAP_BASE_VIEWBOX };
let zoomFrame = null;
// The region the keyboard focus is currently on, if any. Tracked (like
// activeRegionFilter) so raiseHighlightedRegions() can keep a focused or
// selected region's black border painted on top of its neighbours.
let focusedRegion = null;

document.addEventListener("DOMContentLoaded", initFacilityModule);
document.addEventListener("submit", handleAcknowledgeFormSubmit);
document.addEventListener("submit", handleDeleteConfirmSubmit);
document.addEventListener("click", handleDeleteConfirmOk);

// Fetches the current facility snapshot and replaces the local array.
// Used both on first load and again after a WebSocket reconnect (see
// connectFacilitiesSocket), since a dropped connection may have missed
// broadcasts and left the local copy stale.
async function loadFacilities() {
  const response = await fetch("/api/facilities");
  if (!response.ok) {
    throw new Error(`Unexpected response status: ${response.status}`);
  }
  facilities = await response.json();
}

async function initFacilityModule() {
  const module = document.getElementById("facility-module");
  if (!module) {
    return; // Not on the dashboard, or a role with no facility module (staff).
  }

  try {
    await loadFacilities();
  } catch (error) {
    console.error("Could not load facility data:", error);
    return;
  }

  const role = module.dataset.role;
  renderAll(role);
  connectFacilitiesSocket(role);

  const map = document.querySelector(".region-map");
  if (map) {
    const svg = map.querySelector(".italy-map");
    if (svg) {
      setupHighlightOverlays(svg);
      setupMarkerLayer(svg);
    }
    // The map's regions are SVG <path> elements (role="button" +
    // tabindex="0" in _italy_map.html — SVG can't contain a real
    // <button>), so unlike the field-worker "Take ownership" button,
    // Enter/Space activation isn't automatic and has to be wired up by
    // hand alongside the click handler.
    map.addEventListener("click", handleRegionMapClick);
    map.addEventListener("keydown", handleRegionMapKeydown);
    // A keyboard-focused region gets the same black border as a selected
    // one; focusin/focusout bubble (unlike focus/blur), so one listener
    // on the map covers every region path.
    map.addEventListener("focusin", handleRegionMapFocusChange);
    map.addEventListener("focusout", handleRegionMapFocusChange);
    // Markers are SVG <g> elements standing in for buttons, exactly like the
    // region paths, so they need the same hand-wired Enter/Space handling.
    map.addEventListener("click", handleSiteMarkerClick);
    map.addEventListener("keydown", handleSiteMarkerKeydown);
  }

  const resetButton = document.querySelector(".map-reset");
  if (resetButton) {
    resetButton.addEventListener("click", () => resetMapZoom({ refocus: true }));
  }
  // Escape is the conventional "get me back out" for a zoomed view, and it
  // works wherever focus happens to be on the page.
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && zoomedRegion) {
      resetMapZoom({ refocus: true });
    }
  });
  // A resize changes how many screen pixels one user unit is worth, so the
  // markers have to be re-measured or they drift off their intended size.
  window.addEventListener("resize", scaleMarkers);
}

// The selection/focus highlight is drawn as two dedicated overlay <path>
// elements kept as the LAST children of the SVG, rather than by restyling
// (and reordering) the real region paths.
//
// Why overlays instead of just bringing the highlighted region to the
// front: SVG has no z-index, so a region's black border only paints on
// top of its neighbours' white borders if that region comes last in the
// DOM. But physically moving an interactive <path> to the end mid-click
// (the focusin fires between mousedown and mouseup) cancels the click and
// scrambles the tab order. The overlays sidestep that entirely — they're
// non-interactive (pointer-events:none + aria-hidden, see style.css), so
// the real region paths never move and keep working, while a copy of the
// highlighted region's outline is stroked near-black on top of everything.
let selectedOverlay = null; // mirrors the selected (filtered) region
let focusOverlay = null; // mirrors the keyboard-focused region

function setupHighlightOverlays(svg) {
  const makeOverlay = () => {
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("class", "region-highlight");
    path.setAttribute("aria-hidden", "true");
    svg.appendChild(path); // appended last => painted on top of every region
    return path;
  };
  selectedOverlay = makeOverlay();
  focusOverlay = makeOverlay();
}

// Point each overlay at its highlighted region's geometry (or clear it
// when nothing is highlighted). Copying the region's own `d` guarantees
// the black border sits exactly on that region's edge.
function updateHighlightOverlays() {
  setOverlayRegion(selectedOverlay, activeRegionFilter);
  setOverlayRegion(focusOverlay, focusedRegion);
}

function setOverlayRegion(overlay, region) {
  if (!overlay) {
    return;
  }
  if (!region) {
    overlay.removeAttribute("d"); // no `d` => nothing is drawn
    return;
  }
  const source = document.querySelector(`[data-region="${region}"]`);
  if (source) {
    overlay.setAttribute("d", source.getAttribute("d"));
  }
}

// The marker layer is appended AFTER the highlight overlays, so markers paint
// on top of everything including a selected region's border — SVG has no
// z-index, so document order is the only lever (same reason the overlays
// themselves are appended last; see above).
function setupMarkerLayer(svg) {
  mapSvg = svg;
  markerLayer = document.createElementNS("http://www.w3.org/2000/svg", "g");
  markerLayer.setAttribute("class", "site-markers");
  svg.appendChild(markerLayer);
}

function prefersReducedMotion() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

// Grow a box to the map's own aspect ratio, keeping it centred.
//
// Without this the SVG would take its rendered height from whatever viewBox
// we set (the CSS is width:100%, height:auto, so the intrinsic ratio IS the
// viewBox), and the map panel would visibly change shape on every zoom —
// short and wide for Emilia-Romagna, tall and narrow for Lazio. Fixing the
// ratio keeps the panel exactly the same size whatever we're looking at.
function fitToMapAspect(box) {
  const aspect = MAP_BASE_VIEWBOX.width / MAP_BASE_VIEWBOX.height;
  let { x, y, width, height } = box;
  if (width / height > aspect) {
    const target = width / aspect;
    y -= (target - height) / 2;
    height = target;
  } else {
    const target = height * aspect;
    x -= (target - width) / 2;
    width = target;
  }
  return { x, y, width, height };
}

function zoomMapToRegion(region) {
  const shape = region && document.querySelector(`[data-region="${region}"]`);
  if (!shape || !mapSvg) {
    return;
  }
  zoomedRegion = region;

  const box = shape.getBBox();
  const padX = box.width * ZOOM_PADDING_RATIO;
  const padY = box.height * ZOOM_PADDING_RATIO;
  animateViewBox(
    fitToMapAspect({
      x: box.x - padX,
      y: box.y - padY,
      width: box.width + padX * 2,
      height: box.height + padY * 2,
    })
  );

  renderSiteMarkers();
  updateMapControls();
  announceMapState(t("map.zoomed_to", { region }));
}

// Going back to all of Italy clears the region SELECTION too, not just the
// camera. Leaving the filter on while zooming out left the page contradicting
// itself: the map showed the whole country, the list below still showed one
// region's two sites, and that region kept its selected border and
// aria-pressed="true". Same class of bug as the leave module's List/Calendar
// switch, where two views on one page disagreed about what they were showing.
function resetMapZoom({ refocus = false } = {}) {
  const wasZoomed = zoomedRegion;
  zoomedRegion = null;
  clearRegionSelection();
  animateViewBox({ ...MAP_BASE_VIEWBOX });
  renderSiteMarkers();
  updateMapControls();

  if (wasZoomed) {
    announceMapState(t("map.back_to_italy"));
    // Leaving focus on a button that just hid itself strands a keyboard
    // user at the top of the document, so hand focus back to the region
    // they were looking at.
    if (refocus) {
      const shape = document.querySelector(`[data-region="${wasZoomed}"]`);
      if (shape) {
        shape.focus();
      }
    }
  }
}

function animateViewBox(target) {
  if (!mapSvg) {
    return;
  }
  if (zoomFrame !== null) {
    cancelAnimationFrame(zoomFrame);
    zoomFrame = null;
  }
  if (prefersReducedMotion()) {
    applyViewBox(target);
    return;
  }

  const from = { ...currentViewBox };
  const start = performance.now();
  const step = (now) => {
    const progress = Math.min(1, (now - start) / ZOOM_DURATION_MS);
    // Ease-out cubic: quick to leave, gentle to arrive — a linear zoom reads
    // as mechanical because the apparent speed grows as the scale shrinks.
    const eased = 1 - Math.pow(1 - progress, 3);
    applyViewBox({
      x: from.x + (target.x - from.x) * eased,
      y: from.y + (target.y - from.y) * eased,
      width: from.width + (target.width - from.width) * eased,
      height: from.height + (target.height - from.height) * eased,
    });
    zoomFrame = progress < 1 ? requestAnimationFrame(step) : null;
  };
  zoomFrame = requestAnimationFrame(step);
}

function applyViewBox(box) {
  currentViewBox = box;
  // Drives the "regions stop carrying the status once you're inside one"
  // restyle in style.css — see the .italy-map--zoomed block for why.
  mapSvg.classList.toggle("italy-map--zoomed", zoomedRegion !== null);
  mapSvg.setAttribute("viewBox", `${box.x} ${box.y} ${box.width} ${box.height}`);
  // Strokes are specified in user units, so without this a hairline border
  // would thicken by the zoom factor and swallow small regions whole.
  mapSvg.style.setProperty("--map-zoom-scale", String(box.width / MAP_BASE_VIEWBOX.width));
  scaleMarkers();
}

// One user unit is worth `svgWidthInPixels / viewBoxWidth` screen pixels, so
// converting a desired pixel size back into user units keeps every marker the
// same size on screen at any zoom level — including mid-animation.
function scaleMarkers() {
  if (!markerLayer || !mapSvg) {
    return;
  }
  const rendered = mapSvg.getBoundingClientRect().width;
  if (!rendered) {
    return; // not laid out yet (e.g. display:none); nothing to size against
  }
  const unitsPerPixel = currentViewBox.width / rendered;
  markerLayer.querySelectorAll("circle").forEach((circle) => {
    const px = Number(circle.dataset.px);
    circle.setAttribute("r", String(px * unitsPerPixel));
  });
}

// Markers exist only for the region currently zoomed into: twelve dots
// scattered over the whole country would be unreadable at that scale, and the
// full textual list below the map already covers "show me everything".
function renderSiteMarkers() {
  if (!markerLayer) {
    return;
  }
  markerLayer.textContent = "";
  if (!zoomedRegion) {
    return;
  }

  facilities
    .filter((f) => f.region === zoomedRegion && f.map_x != null && f.map_y != null)
    .sort((a, b) => a.name.localeCompare(b.name))
    .forEach((facility) => markerLayer.appendChild(buildSiteMarker(facility)));

  scaleMarkers();
}

function buildSiteMarker(facility) {
  const group = document.createElementNS("http://www.w3.org/2000/svg", "g");
  group.setAttribute("class", `site-marker ${STATUS_VISUAL_CLASS[facility.status]}`);
  group.setAttribute("transform", `translate(${facility.map_x} ${facility.map_y})`);
  group.setAttribute("role", "button");
  group.setAttribute("tabindex", "0");
  group.dataset.facilityId = String(facility.id);

  // Same dual annotation the region shapes use: <title> for the native mouse
  // tooltip, aria-label as the authoritative accessible name. Both carry the
  // status word, so a marker never conveys its state by colour alone.
  const summary = t("map.site_summary", {
    name: facility.name,
    municipality: facility.municipality || facility.region,
    status: t(STATUS_LABEL_KEY[facility.status]),
  });
  group.setAttribute("aria-label", summary);
  const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
  title.textContent = summary;
  group.appendChild(title);

  // Only an unattended alarm gets the pulsing halo — the same "nobody is on
  // it yet" signal the status dots and the landing card already use.
  if (facility.status === "alarm") {
    group.appendChild(makeMarkerCircle("site-marker__halo", MARKER_HALO_PX));
  }
  group.appendChild(makeMarkerCircle("site-marker__dot", MARKER_DOT_PX));
  // A 10px dot is an uncomfortably small target, especially on a touch
  // screen, so an invisible larger circle takes the hits.
  group.appendChild(makeMarkerCircle("site-marker__hit", MARKER_HIT_PX));

  return group;
}

function makeMarkerCircle(className, pixelRadius) {
  const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  circle.setAttribute("class", className);
  // Radius is set later, in screen-pixel terms, by scaleMarkers().
  circle.dataset.px = String(pixelRadius);
  return circle;
}

function handleSiteMarkerClick(event) {
  const marker = event.target.closest(".site-marker");
  if (marker) {
    // Stop the click from also reaching the region underneath, which would
    // immediately re-zoom (or, worse, toggle the filter back off).
    event.stopPropagation();
    activateSiteMarker(marker);
  }
}

function handleSiteMarkerKeydown(event) {
  if (event.key !== "Enter" && event.key !== " ") {
    return;
  }
  const marker = event.target.closest(".site-marker");
  if (!marker) {
    return;
  }
  event.preventDefault();
  event.stopPropagation();
  activateSiteMarker(marker);
}

// One destination, not a parallel one: a marker goes exactly where clicking
// the same site's card in the list goes.
function activateSiteMarker(marker) {
  window.location.href = `/dashboard/sites/${marker.dataset.facilityId}`;
}

function updateMapControls() {
  const resetButton = document.querySelector(".map-reset");
  if (resetButton) {
    resetButton.hidden = !zoomedRegion;
  }
}

function announceMapState(message) {
  const status = document.querySelector(".map-status");
  if (status) {
    status.textContent = message;
  }
}

function handleRegionMapFocusChange(event) {
  const tile = event.target.closest("[data-region]");
  if (!tile) {
    return;
  }
  // Only show the focus overlay for *keyboard* focus (:focus-visible), not
  // for a mouse click (which also focuses the path, as plain :focus).
  // Otherwise clicking a region to DESELECT it would leave a black border
  // behind: the selection overlay clears, but the click-focus overlay
  // wouldn't. Keyboard focus, by contrast, must stay visibly indicated for
  // as long as the region is focused, so there the border correctly stays.
  const keyboardFocused = event.type === "focusin" && tile.matches(":focus-visible");
  focusedRegion = keyboardFocused ? tile.dataset.region : null;
  updateHighlightOverlays();
}

function connectFacilitiesSocket(role, isReconnect = false) {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(`${protocol}//${location.host}/ws/facilities`);

  socket.addEventListener("open", async () => {
    // On the first connection the page already loaded a fresh snapshot
    // in initFacilityModule, so there's nothing to do. On a *reconnect*,
    // though, we were offline for a while and may have missed broadcasts,
    // so the local array could be out of date — pull a fresh snapshot
    // before resuming live updates so the UI doesn't stay silently stale.
    if (!isReconnect) {
      return;
    }
    try {
      await loadFacilities();
      renderAll(role);
    } catch (error) {
      console.error("Could not refresh facility data after reconnecting:", error);
    }
  });

  socket.addEventListener("message", (event) => {
    const update = JSON.parse(event.data);
    // Other modules broadcast over the same ConnectionManager (see ws.py), so
    // dispatch on the type rather than assuming every message is ours.
    if (update.type !== "facility_update") {
      return;
    }
    const facility = facilities.find((f) => f.id === update.facility_id);
    if (!facility) {
      return;
    }
    facility.status = update.status;
    facility.acknowledged_by = update.acknowledged_by;
    renderAll(role);
  });

  socket.addEventListener("close", () => {
    // Simple, deliberately unsophisticated recovery: try again in a
    // few seconds rather than leaving the dashboard silently stale for
    // the rest of the session (e.g. after the dev server reloads, or a
    // laptop wakes from sleep and the old connection is dead). The
    // reconnect flag tells the new socket to re-sync the snapshot on
    // open, since we may have missed updates while disconnected.
    setTimeout(() => connectFacilitiesSocket(role, true), 3000);
  });
}

function renderAll(role) {
  if (role === "manager") {
    renderRegionMap();
    renderFacilityList();
    // Live status changes have to repaint the markers too, or a site could go
    // into alarm while you're looking straight at its dot and nothing moves.
    renderSiteMarkers();
  } else if (role === "field_worker") {
    renderAlarmList();
    renderAttentionList();
  }
}

function renderRegionMap() {
  // [data-region] rather than a class: every tracked region path carries
  // it (see _italy_map.html), and the 14 non-tracked regions rendered
  // for geographic context deliberately don't, so this selector already
  // excludes them without needing a separate "is this one interactive?"
  // check.
  document.querySelectorAll("[data-region]").forEach((tile) => {
    const region = tile.dataset.region;
    const regionFacilities = facilities.filter((f) => f.region === region);
    const worst = regionFacilities.reduce(
      (max, f) => Math.max(max, STATUS_SEVERITY[f.status]),
      0
    );
    const visualClass = SEVERITY_VISUAL_CLASS[worst];

    tile.classList.remove("status-healthy", "status-warning", "status-alarm");
    tile.classList.add(visualClass);

    // The map has no room for on-shape text the way the old button tiles
    // did, so the count/status summary goes in two places that both get
    // updated here, on purpose:
    //  - the <title> child, which browsers show as a native hover
    //    tooltip for sighted mouse users;
    //  - the aria-label attribute, which is what's actually announced
    //    to screen readers. SVG accessible-name computation prefers
    //    aria-label over a <title> child when both are present, and
    //    <title> support is inconsistent across screen readers anyway —
    //    so aria-label is kept as the authoritative one, not just a
    //    fallback, and both are kept in sync so neither path leaves a
    //    user with stale or missing status info.
    const sites = t("common.site_count", { count: regionFacilities.length });
    const summary = t("map.region_summary", {
      region,
      sites,
      status: t(SEVERITY_LABEL_KEY[worst]),
    });
    const title = tile.querySelector("title");
    if (title) {
      title.textContent = summary;
    }
    tile.setAttribute("aria-label", summary);
  });
}

function renderFacilityList() {
  const list = document.querySelector(".facility-list");
  const filterLabel = document.querySelector(".facility-list__filter");
  if (!list) {
    return;
  }

  const visible = activeRegionFilter
    ? facilities.filter((f) => f.region === activeRegionFilter)
    : facilities;

  if (filterLabel) {
    filterLabel.hidden = !activeRegionFilter;
    if (activeRegionFilter) {
      filterLabel.textContent = t("dashboard.filtered_to", { region: activeRegionFilter });
    }
  }

  list.innerHTML = "";
  visible
    .slice()
    .sort((a, b) => a.name.localeCompare(b.name))
    .forEach((facility) => list.appendChild(buildFacilityListItem(facility, { linkDetail: true })));
}

function renderAlarmList() {
  const list = document.querySelector(".facility-list--alarms");
  const emptyMessage = document.querySelector(".facility-list__empty");
  if (!list) {
    return;
  }

  const needsAttention = facilities.filter(
    (f) => f.status === "alarm" || f.status === "alarm_acknowledged"
  );

  list.innerHTML = "";
  needsAttention
    .slice()
    .sort((a, b) => STATUS_SEVERITY[b.status] - STATUS_SEVERITY[a.status])
    .forEach((facility) =>
      list.appendChild(buildFacilityListItem(facility, { withAcknowledge: true, detailLink: true }))
    );

  list.hidden = needsAttention.length === 0;
  if (emptyMessage) {
    emptyMessage.hidden = needsAttention.length > 0;
  }
}

// Field-worker attention (warning) list: sites the technician can open to edit
// the episode's description or mark it completed on the detail page. Same live
// data source as the alarm list, filtered to WARNING.
function renderAttentionList() {
  const list = document.querySelector(".facility-list--attention");
  const emptyMessage = document.querySelector(".facility-list__empty-attention");
  if (!list) {
    return;
  }

  const warnings = facilities.filter((f) => f.status === "warning");

  list.innerHTML = "";
  warnings
    .slice()
    .sort((a, b) => a.name.localeCompare(b.name))
    .forEach((facility) =>
      list.appendChild(buildFacilityListItem(facility, { detailLink: true }))
    );

  list.hidden = warnings.length === 0;
  if (emptyMessage) {
    emptyMessage.hidden = warnings.length > 0;
  }
}

function buildFacilityListItem(facility, { withAcknowledge = false, linkDetail = false, detailLink = false } = {}) {
  const item = document.createElement("li");
  item.dataset.facilityId = facility.id;

  // On the manager list the WHOLE card is a link to the site detail page; on
  // the field-worker list the card is a plain <li> (it holds an action
  // button, and the detail page is manager-only).
  const card = linkDetail ? document.createElement("a") : item;
  card.className = "facility-card" + (linkDetail ? " facility-card--link" : "");
  card.dataset.status = facility.status; // status-coloured left rail (style.css)
  if (linkDetail) {
    card.href = `/dashboard/sites/${facility.id}`;
    item.className = "facility-card-wrap"; // holds the "footprint" behind the card
  }

  const dot = document.createElement("span");
  dot.className = `status-dot ${STATUS_VISUAL_CLASS[facility.status]}`;
  dot.setAttribute("aria-hidden", "true");

  const name = document.createElement("span");
  name.className = "facility-card__name";
  name.textContent = facility.name;

  const status = document.createElement("span");
  status.className = "facility-card__status";
  status.textContent = t(STATUS_LABEL_KEY[facility.status]);
  if (facility.status === "alarm_acknowledged" && facility.acknowledged_by) {
    status.textContent += ` (${facility.acknowledged_by})`;
  }

  card.append(dot, name, status);

  // A plain link to the site detail page, where a field worker resolves an
  // alarm they hold or edits/completes an attention case. Kept as a separate
  // inner link (not a whole-card link) so it can coexist with the inline
  // "take ownership" button on the same card.
  if (detailLink) {
    const link = document.createElement("a");
    link.className = "facility-card__detail-link";
    link.href = `/dashboard/sites/${facility.id}`;
    link.textContent = t("detail.details_link");
    card.appendChild(link);
  }

  if (withAcknowledge && facility.status === "alarm") {
    const form = document.createElement("form");
    form.method = "post";
    form.action = `/facilities/${facility.id}/acknowledge`;
    form.className = "facility-card__ack-form";

    const button = document.createElement("button");
    button.type = "submit";
    button.className = "btn btn-primary";
    button.textContent = t("facility.take_ownership");

    form.appendChild(button);
    card.appendChild(form);
  }

  if (linkDetail) {
    item.appendChild(card);
  }
  return item;
}

function handleRegionMapClick(event) {
  const tile = event.target.closest("[data-region]");
  if (tile) {
    activateRegionTile(tile);
  }
}

function handleRegionMapKeydown(event) {
  // Real <button>s get Enter/Space activation for free; these are SVG
  // <path> elements standing in for buttons (role="button" + tabindex,
  // see _italy_map.html), so that behaviour has to be reimplemented here.
  if (event.key !== "Enter" && event.key !== " ") {
    return;
  }
  const tile = event.target.closest("[data-region]");
  if (!tile) {
    return;
  }
  event.preventDefault(); // stop Space from scrolling the page
  activateRegionTile(tile);
}

// Drops the region filter and every visual trace of it. The single place
// "nothing is selected" is expressed, so the map, the highlight and the list
// can't be left disagreeing about it.
function clearRegionSelection() {
  activeRegionFilter = null;
  document.querySelectorAll("[data-region]").forEach((tile) => {
    tile.setAttribute("aria-pressed", "false");
    tile.classList.remove("is-active");
  });
  updateHighlightOverlays();
  renderFacilityList();
}

function activateRegionTile(tile) {
  // Clicking the selected region again deselects it, which is the same thing
  // as "back to all of Italy" — so it goes through the same function rather
  // than through a second copy of the logic that could drift from it.
  if (tile.getAttribute("aria-pressed") === "true") {
    resetMapZoom();
    return;
  }

  clearRegionSelection();
  activeRegionFilter = tile.dataset.region;
  tile.setAttribute("aria-pressed", "true");
  tile.classList.add("is-active");

  updateHighlightOverlays();
  renderFacilityList();
  zoomMapToRegion(activeRegionFilter);
}

async function handleAcknowledgeFormSubmit(event) {
  const form = event.target;
  if (!form.matches(".facility-card__ack-form")) {
    return;
  }

  event.preventDefault();

  try {
    // redirect: "manual" stops fetch() from silently following the
    // server's 303 and fetching the whole dashboard page for nothing —
    // this endpoint always redirects on success, but the actual state
    // change is picked up from the WebSocket broadcast, not this
    // response's body, so there's nothing useful to follow it for.
    const response = await fetch(form.action, { method: "POST", redirect: "manual" });
    if (response.type !== "opaqueredirect") {
      throw new Error(`Unexpected response: ${response.status}`);
    }
  } catch (error) {
    console.error("Acknowledging in the background failed, falling back to a normal submit:", error);
    form.submit();
  }
}

// --- In-app delete confirmation (admin users page) -----------------------
// Replaces the browser's native confirm(): intercept a form[data-confirm]
// submit, show its message in the shared <dialog id="confirm-dialog">, and
// only submit the form once the user confirms. Falls back to a normal submit
// where <dialog> isn't supported (or JS is off), so the button still works.
let pendingDeleteForm = null;

function handleDeleteConfirmSubmit(event) {
  const form = event.target;
  if (!form.matches("form[data-confirm]")) {
    return;
  }
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog || typeof dialog.showModal !== "function") {
    return; // no <dialog> support -> let the form submit normally
  }
  event.preventDefault();
  pendingDeleteForm = form;
  const message = dialog.querySelector(".confirm-dialog__message");
  if (message) {
    message.textContent = form.getAttribute("data-confirm") || "";
  }

  // The dialog is shared, so every opening must set the wording explicitly —
  // falling back to the defaults stamped on the dialog rather than to
  // whatever the previous action left behind. Without this, unlocking an
  // account offered a red "Delete" button, which is worse than no dialog.
  const title = dialog.querySelector("#confirm-dialog-title");
  if (title) {
    title.textContent =
      form.getAttribute("data-confirm-title") || dialog.dataset.defaultTitle || "";
  }
  const okButton = dialog.querySelector("[data-confirm-ok]");
  if (okButton) {
    okButton.textContent =
      form.getAttribute("data-confirm-ok") || dialog.dataset.defaultOk || "";
    const tone = form.getAttribute("data-confirm-tone") || "danger";
    okButton.classList.toggle("btn-danger", tone === "danger");
    okButton.classList.toggle("btn-primary", tone !== "danger");
  }

  dialog.showModal();
}

function handleDeleteConfirmOk(event) {
  if (!event.target.closest("[data-confirm-ok]")) {
    return;
  }
  const dialog = document.getElementById("confirm-dialog");
  if (dialog) {
    dialog.close();
  }
  if (pendingDeleteForm) {
    const form = pendingDeleteForm;
    pendingDeleteForm = null;
    form.submit(); // native submit() intentionally does NOT re-fire "submit"
  }
}

/* --- Copy-to-clipboard (devices module) ---------------------------------
 *
 * Progressive enhancement for the connection details on a device page: the
 * value is always plain selectable text, and the button just saves people
 * the selection. Delegated from the document so it also works on markup the
 * devices module injects later.
 *
 * The confirmation replaces the button's TEXT rather than flashing a colour,
 * so a screen reader announces it too.
 */
document.addEventListener("click", async (event) => {
  const button = event.target.closest(".js-copy");
  if (!button) {
    return;
  }
  const value = button.getAttribute("data-copy") || "";
  try {
    await navigator.clipboard.writeText(value);
  } catch (error) {
    // Clipboard access can be refused (insecure origin, denied permission).
    // Nothing to recover: the value is right there to select by hand.
    console.warn("Could not copy to the clipboard:", error);
    return;
  }
  const original = button.textContent;
  button.textContent = button.getAttribute("data-copied") || original;
  button.disabled = true;
  window.setTimeout(() => {
    button.textContent = original;
    button.disabled = false;
  }, 1500);
});

/* --- Devices drawer: instant filtering ------------------------------------
 *
 * The SERVER already filters this list (see filter_rooms in app/devices.py) —
 * that's what makes the drawer usable with JavaScript off, which matters
 * because the drawer, not the 3D canvas, is this module's accessible
 * interface. This is only the enhancement on top: filter as you type, and
 * hide the submit button that's doing the work when JS is absent.
 *
 * Deliberately lives here rather than in office3d.js: a browser with no WebGL
 * still gets instant filtering, because it has nothing to do with 3D.
 */
(function initDeviceDrawer() {
  const drawer = document.getElementById("device-drawer");
  if (!drawer) {
    return;
  }
  const search = document.getElementById("device-search");
  const kindFilter = document.getElementById("device-kind-filter");
  const statusFilter = document.getElementById("device-status-filter");
  const floorFilter = document.getElementById("device-floor-filter");
  const submit = document.getElementById("device-filter-submit");
  const noResults = document.getElementById("device-no-results");
  const rows = Array.from(drawer.querySelectorAll(".device-row-wrap"));

  if (submit) {
    submit.hidden = true;
  }

  function apply() {
    const needle = (search ? search.value : "").trim().toLowerCase();
    const kind = kindFilter ? kindFilter.value : "";
    const status = statusFilter ? statusFilter.value : "";
    const floor = floorFilter ? floorFilter.value : "";
    let visibleCount = 0;

    rows.forEach((row) => {
      const matches =
        (!needle || row.dataset.search.includes(needle)) &&
        (!kind || row.dataset.kind === kind) &&
        (!status || row.dataset.status === status) &&
        (!floor || row.dataset.floor === floor);
      row.hidden = !matches;
      if (matches) {
        visibleCount += 1;
      }
    });

    // A room whose devices are all filtered out is noise while searching, but
    // meaningful while browsing — same rule the server applies.
    const filtering = Boolean(needle || kind || status);
    drawer.querySelectorAll(".room-group").forEach((group) => {
      const groupRows = group.querySelectorAll(".device-row-wrap");
      const anyVisible = Array.from(groupRows).some((row) => !row.hidden);
      const floorMatches = !floor || group.dataset.floor === floor;
      group.hidden = !floorMatches || (filtering && !anyVisible);
    });

    if (noResults) {
      noResults.hidden = visibleCount > 0;
    }
  }

  [search, kindFilter, statusFilter, floorFilter].forEach((control) => {
    if (!control) {
      return;
    }
    control.addEventListener("input", apply);
    control.addEventListener("change", apply);
  });

  // Enter in the search box would otherwise submit the form and round-trip
  // for a result that's already on screen.
  drawer.querySelector(".drawer__filters").addEventListener("submit", (event) => {
    event.preventDefault();
    apply();
  });

  apply();
})();
