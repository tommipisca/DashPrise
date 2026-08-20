/**
 * Click-to-place map for the site-registry form (templates/site_form.html).
 *
 * Loaded only by that page, like office3d.js is loaded only by the devices
 * page — app.js already runs everywhere and there is no reason to grow it.
 *
 * PROGRESSIVE ENHANCEMENT, IN THE STRICT SENSE
 * The latitude and longitude inputs are the real control: they are required,
 * they submit on their own, and the server validates them. This map is a
 * faster way to fill them in. With JavaScript off the page still works and the
 * SVG is simply a picture of Italy.
 *
 * WHY THE PROJECTION CONSTANTS ARE HERE AT ALL
 * app/geo.py is the single source of truth and the rest of the app keeps the
 * projection server-side. Turning a click into coordinates has to happen
 * locally, though — a round trip per click would be absurd — so geo.py hands
 * the constants to the template, which embeds them as JSON. This file applies
 * numbers it was given; it does not carry its own copy of the calibration.
 */

(function () {
  const picker = document.getElementById("site-picker");
  const source = document.getElementById("site-projection");
  if (!picker || !source) {
    return;
  }

  const svg = picker.querySelector(".italy-map");
  const latInput = document.getElementById("latitude");
  const lonInput = document.getElementById("longitude");
  const regionSelect = document.getElementById("region");
  if (!svg || !latInput || !lonInput || !regionSelect) {
    return;
  }

  const C = JSON.parse(source.textContent);
  const BASE = { x: C.viewbox[0], y: C.viewbox[1], width: C.viewbox[2], height: C.viewbox[3] };

  // --- the projection, applied from the constants the server handed over ---

  function project(lat, lon) {
    const merc = -(Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) * 180) / Math.PI;
    return [C.x_scale * lon + C.x_offset, C.y_scale * merc + C.y_offset];
  }

  function unproject(x, y) {
    const lon = (x - C.x_offset) / C.x_scale;
    const merc = (y - C.y_offset) / C.y_scale;
    const lat = ((2 * Math.atan(Math.exp((-merc * Math.PI) / 180)) - Math.PI / 2) * 180) / Math.PI;
    return [lat, lon];
  }

  // --- the map is a visual aid, not a second interface ---
  //
  // _italy_map.html marks its six regions role="button" tabindex="0" because on
  // the sites page they really are buttons. Here they do nothing on their own,
  // and leaving them focusable would offer a keyboard or screen-reader user six
  // controls that lead nowhere. The inputs above are the accessible interface,
  // and they are complete — the same call the devices module makes about its
  // 3D scene.
  svg.setAttribute("aria-hidden", "true");
  svg.querySelectorAll("[data-region]").forEach((shape) => {
    shape.removeAttribute("role");
    shape.removeAttribute("tabindex");
    shape.removeAttribute("aria-pressed");
  });

  // --- camera ---------------------------------------------------------------

  // Grow a box to the map's own aspect ratio, keeping it centred, so the panel
  // never changes shape as the region changes. (Same reasoning as app.js: with
  // width:100%/height:auto the viewBox IS the intrinsic ratio.)
  function fitToAspect(box) {
    const aspect = BASE.width / BASE.height;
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

  let view = { ...BASE };

  function applyView(box) {
    view = box;
    svg.setAttribute("viewBox", `${box.x} ${box.y} ${box.width} ${box.height}`);
    svg.style.setProperty("--map-zoom-scale", String(box.width / BASE.width));
    sizeMarker();
  }

  // An outline copy of the chosen region, kept above every other shape.
  //
  // Without it the picker is unusable: zooming mutes all the fills, so the
  // region you are supposed to be clicking inside is a near-white shape with
  // no visible edge against a near-white panel. An overlay rather than a
  // stroke on the region itself for the reason recorded in app.js — SVG has no
  // z-index, so a neighbouring region drawn later would paint over the border.
  const outline = document.createElementNS("http://www.w3.org/2000/svg", "path");
  outline.setAttribute("class", "region-highlight");
  outline.setAttribute("aria-hidden", "true");
  svg.appendChild(outline);

  function focusRegion(region) {
    const shape = region && svg.querySelector(`[data-region="${region}"]`);
    svg.classList.toggle("italy-map--zoomed", Boolean(shape));
    svg.querySelectorAll("[data-region]").forEach((s) =>
      s.classList.toggle("is-active", s.getAttribute("data-region") === region)
    );
    if (!shape) {
      outline.removeAttribute("d"); // no `d` => nothing drawn
      applyView({ ...BASE });
      return;
    }
    // Copying the region's own path guarantees the border sits exactly on its
    // edge rather than approximating it.
    outline.setAttribute("d", shape.getAttribute("d"));
    const box = shape.getBBox();
    const padX = box.width * 0.16;
    const padY = box.height * 0.16;
    applyView(fitToAspect({
      x: box.x - padX,
      y: box.y - padY,
      width: box.width + padX * 2,
      height: box.height + padY * 2,
    }));
  }

  // --- the placed point -----------------------------------------------------

  const marker = document.createElementNS("http://www.w3.org/2000/svg", "g");
  marker.setAttribute("class", "site-marker site-marker--picked");
  marker.setAttribute("aria-hidden", "true");
  const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
  dot.setAttribute("class", "site-marker__dot");
  marker.appendChild(dot);
  marker.hidden = true;
  svg.appendChild(marker); // last child => painted over every region

  function sizeMarker() {
    const rendered = svg.getBoundingClientRect().width;
    if (!rendered) {
      return;
    }
    // Constant size on screen whatever the zoom, same rule as the sites map.
    dot.setAttribute("r", String(6 * (view.width / rendered)));
  }

  function showMarkerAt(lat, lon) {
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) {
      marker.hidden = true;
      return;
    }
    const [x, y] = project(lat, lon);
    marker.setAttribute("transform", `translate(${x} ${y})`);
    marker.hidden = false;
    sizeMarker();
  }

  function readTypedCoordinates() {
    // The inputs accept a comma as the decimal separator, like the server does.
    const lat = parseFloat(latInput.value.replace(",", "."));
    const lon = parseFloat(lonInput.value.replace(",", "."));
    return [lat, lon];
  }

  function refreshFromInputs() {
    showMarkerAt(...readTypedCoordinates());
  }

  // --- interaction ----------------------------------------------------------

  svg.addEventListener("click", (event) => {
    // getScreenCTM().inverse() is what converts a viewport pixel into the SVG's
    // own coordinate space, correctly accounting for the current viewBox, the
    // element's size and any page scroll.
    const point = svg.createSVGPoint();
    point.x = event.clientX;
    point.y = event.clientY;
    const local = point.matrixTransform(svg.getScreenCTM().inverse());

    const [lat, lon] = unproject(local.x, local.y);
    // Four decimals is about 10 m — far finer than this map can be clicked,
    // and it keeps the field readable instead of showing 17 digits.
    latInput.value = lat.toFixed(4);
    lonInput.value = lon.toFixed(4);
    showMarkerAt(lat, lon);
  });

  regionSelect.addEventListener("change", () => focusRegion(regionSelect.value));
  latInput.addEventListener("input", refreshFromInputs);
  lonInput.addEventListener("input", refreshFromInputs);
  window.addEventListener("resize", sizeMarker);

  // Editing an existing site opens on that site, already placed.
  focusRegion(regionSelect.value);
  refreshFromInputs();
})();
