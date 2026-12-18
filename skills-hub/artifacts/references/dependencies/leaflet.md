# Leaflet maps

Use a map to show trails, places, or route stops from a location search. Do not use it for data that has no place on a map.

## Data

- The `geo-service` skill's search returns a `map_id`, which expires after 7 days.
- Map JSON is `places` or `route` (items with `maps_url`, no coordinates) or `trail` (`lines` and items with `lat`/`lng`).
- The location service runs only on this machine, so the data is copied in while you author. Where the data goes for each kind: [capabilities](../capabilities.md).

## Static page

Select `--vendor leaflet` at `init`. `add-map` refuses a page without it.

1. Search with the `geo-service` skill and keep the `map_id`.
2. Run `add-map` with one `--slot` per map. `main` is the default; routine days use `day-1`, `day-2` and so on.

   ```bash
   battuta-artifact add-map --project procurement --artifact sizing \
     --map-id m_0123456789ab --slot day-1 --json
   ```

3. Keep the page's prose. `add-map` writes only its slot block.

The reader sees trails as lines with pins; places and route stops as a numbered list with map links (no pins); a directions link per route day; and a note if tiles fail. Flags and errors: the `add-map` entry in [commands](../commands.md).

## App

Use `init --kind app --vendor leaflet`, or add the library as [capabilities](../capabilities.md) describes. Leaflet ships no TypeScript types and build runs typecheck, so also add them:

```sh
pnpm add -D --save-exact @types/leaflet@1.9.23
```

Before you build, copy the map JSON into `src/maps/`.

```sh
curl -fsS http://127.0.0.1:8904/maps/<map_id> -o src/maps/main.json
```

```tsx
// src/components/LocationMap.tsx
import { useEffect, useRef } from "react";
import { map, tileLayer, polyline, marker, divIcon, latLngBounds } from "leaflet";
import mapJson from "../maps/main.json";

type MapData = {
  kind: "places" | "route" | "trail";
  lines?: [number, number][][];
  items: { item_id: string; name: string; lat?: number; lng?: number; maps_url: string }[];
  days?: { item_ids: string[]; directions_url: string }[];
  attribution: string[];
};
const data = mapJson as unknown as MapData;
// Only trails carry coordinates; places and route stops are shown as a list.
const pinned = data.items.filter((item) => item.lat !== undefined && item.lng !== undefined);
const drawable = (data.lines?.length ?? 0) > 0 || pinned.length > 0;

export function LocationMap() {
  const host = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = host.current;
    if (!el || !drawable) return;
    const leaflet = map(el, { scrollWheelZoom: false });
    tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(leaflet);
    const bounds = latLngBounds([]);
    for (const line of data.lines ?? []) {
      bounds.extend(polyline(line, { color: "#1d6f5f", weight: 4 }).addTo(leaflet).getBounds());
    }
    const pin = divIcon({ className: "map-pin", iconSize: [14, 14] });
    for (const item of pinned) {
      const point: [number, number] = [item.lat!, item.lng!];
      marker(point, { icon: pin, title: item.name }).addTo(leaflet);
      bounds.extend(point);
    }
    leaflet.fitBounds(bounds, { padding: [20, 20] });
    return () => {
      leaflet.remove();
    };
  }, []);

  return (
    <figure>
      {drawable && <div ref={host} style={{ height: 360 }} role="region" aria-label="Map" />}
      <ol>
        {data.items.map((item) => (
          <li key={item.item_id}>
            {item.name} <a href={item.maps_url} rel="noopener">Open in Google Maps</a>
          </li>
        ))}
      </ol>
      {data.days?.map((day, index) => (
        <p key={index}>
          <a href={day.directions_url} rel="noopener">
            Day {index + 1} directions ({day.item_ids.length} stops)
          </a>
        </p>
      ))}
      <figcaption>{data.attribution.join(" ")}</figcaption>
    </figure>
  );
}
```

Style `.map-pin` in `src/styles.css` (for example a small filled circle in `--paint`). The Leaflet CSS is already imported from `src/vendor/leaflet.css` when you chose `--vendor leaflet`. If tiles may fail, keep the list visible: it carries every link.

## Rules

- Never write the owner's coordinates, place IDs or service keys into a page or app. Use only the copied map JSON.
- Never add coordinates for places or route stops.
- Keep the attribution: the map data's `attribution` entries and the tile credit.
- On `MAP_NOT_FOUND`, run the search again.
- OpenStreetMap tiles are for light use. A heavily used public page or app needs another tile provider.
- Keep the item list as the full content. The map only shows it.
