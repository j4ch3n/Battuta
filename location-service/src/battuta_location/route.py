"""Routine ordering, day splitting and Google Maps directions links."""

from urllib.parse import quote

from .config import LocationError
from .geo import distance_m
from .store import Item

MODES = ("walking", "bicycling", "driving", "transit")
MAX_STOPS_PER_DAY = 9


def order_stops(start: tuple[float, float] | None, stops: list[Item]) -> list[Item]:
    """Nearest neighbour. Without a start, the first stop given is the first stop visited."""
    if not stops:
        return []
    remaining, ordered, current = list(stops), [], start
    if current is None:
        first = remaining.pop(0)
        ordered.append(first)
        current = (first.lat, first.lng)
    while remaining:
        nearest = min(remaining, key=lambda stop: distance_m(current, (stop.lat, stop.lng)))
        remaining.remove(nearest)
        ordered.append(nearest)
        current = (nearest.lat, nearest.lng)
    return ordered


def chunk(stops: list[Item], per_day_max: int) -> list[list[Item]]:
    if not 1 <= per_day_max <= MAX_STOPS_PER_DAY:
        raise LocationError("invalid_input", f"per_day_max must be 1-{MAX_STOPS_PER_DAY}")
    return [stops[i:i + per_day_max] for i in range(0, len(stops), per_day_max)]


def directions_url(origin: tuple[float, float] | None, day: list[Item], mode: str) -> str:
    if mode not in MODES:
        raise LocationError("invalid_input", f"mode must be one of {', '.join(MODES)}")
    if origin is None:
        start, path = day[0], day[1:]
        query = [("origin", start.name), ("origin_place_id", start.source_id)]
    else:
        path = day
        query = [("origin", f"{origin[0]},{origin[1]}")]
    destination = path[-1] if path else day[0]
    waypoints = path[:-1]
    query += [("destination", destination.name), ("destination_place_id", destination.source_id)]
    if waypoints:
        query += [("waypoints", "|".join(w.name for w in waypoints)),
                  ("waypoint_place_ids", "|".join(w.source_id for w in waypoints))]
    query = [("api", "1")] + query + [("travelmode", mode)]
    return "https://www.google.com/maps/dir/?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in query)
