# Leaflet maps

Create every map with `battuta-artifact add-map` from a location search, as the `geo-service` skill describes. Do not write map code, map containers or tile URLs by hand. The template provides the Leaflet library and the OpenStreetMap tile layer, and `add-map` draws them.

Select `--vendor leaflet` at `init`. The page's import map then provides the library, and `add-map` refuses a page without it.

## Create a map

1. Run the search with `location_find` or `location_route` through the `geo-service` skill, and keep the returned `map_id`.
2. Run `add-map` with that `map_id`. Use one `--slot` per map; `main` is the default, and routine days use `day-1`, `day-2` and so on.
3. Keep the page's own prose and headings. `add-map` writes only its slot block.

## What the reader sees

- Trails: a line for each trail section, with the trail's pin and a map link.
- Places and routine stops: a numbered list, each with a map link. Places have no pins on the map; the page keeps names and links.
- Routine days: a directions link after the list.
- Tiles fail to load: the list and its links stay, with a note that says so.

## Rules

- Never paste coordinates, place IDs or service keys into the page.
- Keep the attribution block `add-map` writes. It names the map data sources.
- A `map_id` expires after 7 days. If `add-map` reports `MAP_NOT_FOUND`, run the search again.
