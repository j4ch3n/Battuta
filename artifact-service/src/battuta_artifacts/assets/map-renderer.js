// Draws each battuta-map slot with the Leaflet library from the page's import map, on OpenStreetMap tiles.
// Places and routes: numbered markers with popups, plus a text list whose "Open in Google Maps" links
// still work when tiles fail. Trails: one polyline per OSM way. Routine days: a directions link after the list.
import { map as createMap, tileLayer, marker, polyline, latLngBounds, divIcon } from "leaflet";

const TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILE_ATTRIBUTION =
  '© <a href="https://www.openstreetmap.org/copyright" rel="noopener">OpenStreetMap</a> contributors';
const TILE_TIMEOUT_MS = 8000;

function link(href, text) {
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.rel = "noopener";
  anchor.target = "_blank";
  anchor.textContent = text;
  return anchor;
}

function note(text) {
  const paragraph = document.createElement("p");
  paragraph.className = "battuta-map-note";
  paragraph.textContent = text;
  return paragraph;
}

function popup(item) {
  const box = document.createElement("div");
  const title = document.createElement("strong");
  title.textContent = item.name;
  box.append(title);
  if (item.verification !== "verified")
    box.append(note("Pin not verified: check the address before you go."));
  box.append(link(item.maps_url, "Open in Google Maps"));
  return box;
}

function numbered(order) {
  return divIcon({
    className: "battuta-pin",
    html: Number.isInteger(order) ? String(order) : "",
    iconSize: [26, 26],
  });
}

function drawSlot(element, payload) {
  const leaflet = createMap(element);
  const points = [];
  let loaded = 0;
  tileLayer(TILE_URL, { maxZoom: 19, attribution: TILE_ATTRIBUTION })
    .on("tileload", () => {
      loaded += 1;
    })
    .addTo(leaflet);
  setTimeout(() => {
    if (loaded === 0)
      element.after(
        note("The map tiles did not load. Every stop below still links to Google Maps."),
      );
  }, TILE_TIMEOUT_MS);

  for (const line of payload.lines ?? []) {
    polyline(line, { color: "#1d6f5f", weight: 4 }).addTo(leaflet);
    points.push(...line);
  }
  const list = document.createElement("ol");
  list.className = "battuta-map-stops";
  for (const item of payload.items ?? []) {
    // Places carry no coordinates (Google's cache limit), so they appear in the list only.
    if (Number.isFinite(item.lat) && Number.isFinite(item.lng)) {
      const point = [item.lat, item.lng];
      marker(point, { icon: numbered(item.order), title: item.name })
        .bindPopup(popup(item))
        .addTo(leaflet);
      points.push(point);
    }
    const row = document.createElement("li");
    row.append(`${item.name} `, link(item.maps_url, "Open in Google Maps"));
    list.append(row);
  }

  let anchor = element;
  if (points.length > 0) {
    leaflet.fitBounds(latLngBounds(points), { padding: [24, 24] });
  } else {
    anchor = note("No pins for these places. Each one below links to Google Maps.");
    element.replaceWith(anchor);
  }
  if (list.children.length > 0) {
    anchor.after(list);
    anchor = list;
  }
  for (const day of payload.days ?? []) {
    const paragraph = document.createElement("p");
    paragraph.append(
      link(day.directions_url, `Open directions in Google Maps (${day.item_ids.length} stops)`),
    );
    anchor.after(paragraph);
    anchor = paragraph;
  }
}

for (const element of document.querySelectorAll(".battuta-map")) {
  const node = document.querySelector(
    `script[type="application/json"][data-slot="${CSS.escape(element.dataset.slot)}"]`,
  );
  if (node) drawSlot(element, JSON.parse(node.textContent));
}
