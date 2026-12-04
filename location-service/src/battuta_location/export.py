"""KML and CSV exports for Google My Maps. Files are written 0600 under the service data directory."""

import csv
import io
import os
from pathlib import Path
from xml.sax.saxutils import escape

from .config import LocationError
from .geo import maps_search_url
from .store import Store

FORMATS = ("kml", "csv")


def write_export(map_id: str, fmt: str, store: Store, out_dir: Path) -> Path:
    if fmt not in FORMATS:
        raise LocationError("invalid_input", "format must be kml or csv")
    data = store.load_map(map_id)
    if data["kind"] == "trail":
        if fmt == "csv":
            raise LocationError("invalid_input", "use kml for trails")
        text = _kml([_trail_placemark(data)])
    else:
        rows = _rows(data, store)
        text = _kml([_point_placemark(*row) for row in rows]) if fmt == "kml" else _csv(rows)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{map_id}.{fmt}"
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)
    return path.resolve()


def _rows(data: dict, store: Store) -> list[tuple]:
    """(label, name, address, lat, lng, place_id) in the order the map gives."""
    entries = data.get("items", [])
    stored = {item.item_id: item for item in store.items([entry["item_id"] for entry in entries])}
    if len(stored) != len(entries):
        raise LocationError("map_not_found", "map not found or expired; run the search again")
    rows = []
    for entry in entries:
        item = stored[entry["item_id"]]
        label = f"{entry['order']}. {item.name}" if "order" in entry else item.name
        rows.append((label, item.name, item.address, item.lat, item.lng, item.source_id))
    return rows


def _kml(placemarks: list[str]) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            + "".join(placemarks) + "</Document></kml>\n")


def _point_placemark(label, name, address, lat, lng, place_id) -> str:
    return (f"<Placemark><name>{escape(label)}</name><description>{escape(address)}</description>"
            f"<Point><coordinates>{lng},{lat},0</coordinates></Point></Placemark>")


def _trail_placemark(data: dict) -> str:
    lines = "".join(
        "<LineString><coordinates>" + " ".join(f"{lng},{lat},0" for lat, lng in way) + "</coordinates></LineString>"
        for way in data.get("lines", []))
    return f"<Placemark><name>{escape(data.get('name', ''))}</name><MultiGeometry>{lines}</MultiGeometry></Placemark>"


def _csv(rows: list[tuple]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["name", "address", "lat", "lng", "google_maps_url"])
    for _, name, address, lat, lng, place_id in rows:
        writer.writerow([name, address, lat, lng, maps_search_url(name, place_id)])
    return buffer.getvalue()
