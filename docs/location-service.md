# Location service operations

One local server at `http://127.0.0.1:8904` (`/mcp`, `/health`, `/maps/{map_id}`) finds places of interest, OpenStreetMap trails and ordered routines, and writes KML or CSV exports for Google My Maps. CoS and the coder and researcher workers reach it as the `battuta-location` MCP server. Its tools return a `map_id` for each result set; the artifact command reads that map to draw it on a page.

## Tools

| Tool              | Purpose                                                                                                       |
| ----------------- | ------------------------------------------------------------------------------------------------------------- |
| `location_find`   | Places (`kind: "places"`, Google Places) or one trail (`kind: "trail"`, OpenStreetMap) near an origin.        |
| `location_route`  | Order stops (item ids or `{query}` entries) nearest first, split into days, with one directions link per day. |
| `location_export` | Write a map as `kml` or `csv` for Google My Maps. Returns the file path only.                                 |

`location_find` parameters: `query` (required; for trails `hiking` or `running`), `origin` (`{lat,lng}`, `{address}` or `{place}`; trails require one), `radius_m` (1–50000, default 10000), `limit` (1–20, default 10), `min_rating`, `min_reviews`, `open_now` (places only) and `exclude` (item ids already shown). A trail search widens once, to twice the radius capped at 50 km, and reports a warning when it does.

`location_route` parameters: `stops`, `origin` (optional; orders the stops from it), `mode` (`walking`, `bicycling`, `driving` or `transit`) and `per_day_max` (1–9). A day's directions link starts at its first stop and never carries the owner's coordinates, because artifacts publish those links.

Trails export as KML only. Each OpenStreetMap way is one polyline; ways are not joined.

## Results and payloads

Each result has a `map_id`, which identifies a result set (not a place). `GET /maps/{map_id}` returns the stored map payload as JSON:

- places: `{"kind":"places","items":[{"item_id","place_id","name"}],"attribution":[…]}`, with no coordinates;
- routes: `{"kind":"route","items":[{"item_id","place_id","name","order"}],"days":[{"item_ids","directions_url"}],"attribution":[…]}`;
- trails: `{"kind":"trail","name","lines":[[[lat,lng],…],…],"attribution":[…]}`. The coordinates are the trail's own, not the owner's.

Place payloads hold only Google place ids, so artifact pages look up locations in the browser. Tool results give the owner's distance and each place's `maps_url`, never the raw coordinates of the owner's origin.

## Storage and retention

- Data lives in `~/.battuta/location-service/`: `location.sqlite3` (maps, items and quota counters) and `exports/`.
- Maps, items and exports are kept for 7 days. Expired maps return `map_not_found`. Each save removes anything older.
- Exports are written with mode `0600`.
- The owner's pin is never stored by this service; it is held by the CoS `location-client` extension for 30 minutes.

## Quotas and errors

Each count is per UTC day and checked before the upstream call: Google Places searches 500, Google geocoding 500, Overpass trail queries 200. Exhaustion returns `quota_exhausted` until the next day. The service never caches Places results, because Google's terms limit storing place data; Overpass results are not cached either.

Errors are JSON with `code` and `message`. The message never contains a key, coordinates or an upstream payload.

| Code                 | Meaning                                                             |
| -------------------- | ------------------------------------------------------------------- |
| `invalid_input`      | An argument is out of range or a required one is missing.           |
| `missing_server_key` | `GOOGLE_MAP_SERVER_API_KEY` is not set; Google tools cannot run.    |
| `origin_not_found`   | The address or place could not be located.                          |
| `quota_exhausted`    | A daily limit is reached, or Google answered with a quota error.    |
| `upstream_error`     | Google or OpenStreetMap failed or was unreachable; retry later.     |
| `map_not_found`      | The `map_id` is unknown or expired (also the `/maps/{map_id}` 404). |
| `internal_error`     | An unexpected failure; the cause is not returned.                   |

## Keys and restrictions

- `GOOGLE_MAP_SERVER_API_KEY` is used by the service only, for Places and Geocoding. Restrict it to those two APIs in Google Cloud and set a daily quota and budget alert. It is never sent to a browser.
- `GOOGLE_MAP_EMBED_API_KEY` is the browser key for Maps JavaScript. It appears in artifact pages, so it is public by design. Restrict it to Maps JavaScript API and Places API (New), with an HTTP referrer for the artifact domain (`BATTUTA_ARTIFACT_BASE_URL/*`). The artifact server fills it in when it serves a page; see [artifact service](artifact-service.md#serving-behavior-and-security).

OpenStreetMap requests send `User-Agent: battuta-location/0.1 (https://github.com/j4ch3n/Battuta)`.

## Privacy

Coordinates from the owner's pin or address appear only in tool arguments and the owner's own replies. The service does not log them. Exports and maps hold the trail and place data the owner asked for. `/health` and `/maps/{map_id}` refuse requests whose `Host` header is not this machine, so a web page cannot read them through DNS rebinding.
