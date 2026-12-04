/* global google */
// Draws each battuta-map slot with the Maps JavaScript API: places as markers, routes as numbered
// markers with directions links, trails as one polyline per OSM way.
window.battutaMaps = async function battutaMaps() {
  if (document.readyState === "loading") {
    await new Promise((resolve) =>
      document.addEventListener("DOMContentLoaded", resolve, { once: true }),
    );
  }
  const { Map, LatLngBounds, Polyline } = await google.maps.importLibrary("maps");
  const { Place } = await google.maps.importLibrary("places");
  for (const element of document.querySelectorAll(".battuta-map")) {
    const node = document.querySelector(
      `script[type="application/json"][data-slot="${CSS.escape(element.dataset.slot)}"]`,
    );
    if (!node) continue;
    const payload = JSON.parse(node.textContent);
    const map = new Map(element, { center: { lat: 0, lng: 0 }, zoom: 2, mapTypeControl: false });
    const bounds = new LatLngBounds();
    if (payload.kind === "trail") {
      for (const line of payload.lines) {
        const path = line.map(([lat, lng]) => ({ lat, lng }));
        new Polyline({ map, path, strokeColor: "#1d6f5f", strokeWeight: 4 });
        path.forEach((point) => bounds.extend(point));
      }
    } else {
      for (const item of payload.items) {
        const place = new Place({ id: item.place_id });
        try {
          await place.fetchFields({ fields: ["location", "displayName"] });
        } catch {
          continue;
        }
        if (!place.location) continue;
        // shortcut: legacy google.maps.Marker; switch to AdvancedMarkerElement once a Map ID is configured
        new google.maps.Marker({
          map,
          position: place.location,
          title: place.displayName || item.name,
          label: item.order ? String(item.order) : undefined,
        });
        bounds.extend(place.location);
      }
    }
    if (!bounds.isEmpty()) map.fitBounds(bounds);
    for (const day of payload.days || []) {
      const link = document.createElement("a");
      link.href = day.directions_url;
      link.rel = "noopener";
      link.textContent = `Open directions in Google Maps (${day.item_ids.length} stops)`;
      element.after(link);
    }
  }
};
