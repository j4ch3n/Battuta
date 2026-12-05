---
name: geo-service
description: Use when the owner asks for places, shops, cafes, trails or a day plan near a location, a travel itinerary on a map, or a Google My Maps file; also when the owner shares a location pin.
---

# Geo service

The `battuta-location` MCP server finds places of interest, trails and ordered routines, and turns them into map pages or export files. It returns results with a `map_id`, which any map page can use.

## Choose the start point

1. An address or named place from the owner's message or booking email comes first: pass it as `origin` (`{address}` or `{place}`).
2. Otherwise call `current_location`. It returns `{lat, lng, age_s}` for a pin sent in the last 30 minutes, or `{status: "none"}`.
3. If there is no pin, ask the owner to send a Telegram location pin, then carry on when they write again. The pin does not start a turn by itself.
4. Without any start point, places can still be searched with no `origin`. Trails and routines that need a start point must ask for one.

Coordinates stay in the tools. Never write them into chat, a page or a memory.

## Tools

- `location_find`: `kind` is `places` or `trail`, `query` is the search text (for trails, `hiking` or `running`), with optional `origin`, `radius_m` (1–50000), `limit` (1–20), `min_rating`, `min_reviews`, `open_now`, and `exclude`. Places come from Google and the bot picks them itself; the owner does not review them. Trails come from OpenStreetMap, one trail nearest first. For "another one", pass the earlier `item_id`s in `exclude`.
- `location_route`: orders stops into days. `stops` are `item_id`s from an earlier result, or `{query}` entries. Optional `origin`, `mode` (`walking`, `bicycling`, `driving` or `transit`), and `per_day_max` (1–9). Each day gets a Google Maps directions link.
- `location_export`: writes a KML or CSV file for Google My Maps. Trails export as `kml` only. It returns only the file path.

Each result has `map_id`, `items` (with `item_id`, `name`, `distance_m`, `maps_url`) and `warnings`. Show the owner the name, the distance and the `maps_url`. Mention any warning.

## Showing results

- In chat: list the items with name, distance and the `maps_url`.
- On a page: a worker runs `battuta-artifact add-map --project <project> --artifact <name> --map-id <map_id>`, once per day with `--slot day-1`, `--slot day-2` and so on. Adding a map creates the page as a staged unpublished web-page draft; the owner gets a screenshot of it through Telegram for review (not publish approval, not sharing the file or URL), and serving it on the artifact host needs the owner's later explicit serve/publish instruction. Serving never attaches it on Telegram or shares it externally. Do not paste map data into the page yourself.
- As a file: call `location_export`, then attach the returned path with the pi-telegram file-send tool (`telegram_attach`) only when the owner explicitly asks for the file; otherwise report that the file is a local draft and give its path. Never open, read or paste the file.

## Errors

- `quota_exhausted`: the daily search limit is reached. Tell the owner to try tomorrow.
- `origin_not_found`: ask for a clearer address or place.
- `map_not_found`: the result expired after 7 days. Run the search again.
- `missing_server_key`: the Google key is not configured. Tell the owner; do not retry.
- `invalid_input`: fix the arguments, then retry once.

## Memory

Never save a pin as home, and never store coordinates in memory. Only when the owner explicitly asks for a home address, record it through the memory tools you have.
