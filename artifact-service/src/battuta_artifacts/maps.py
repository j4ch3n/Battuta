"""Inline one location map into an artifact page drawn with the Leaflet library from the page's import map."""

import json
from html import escape
import re
from pathlib import Path
import urllib.error
import urllib.request

from .html_insert import insert_before_body_end
from .registry import ArtifactError, NotFound

LOCATION_URL = "http://127.0.0.1:8904"
MAP_ID = re.compile(r"m_[0-9a-f]{12}")
SLOT = re.compile(r"[a-z0-9-]{1,32}")
LEAFLET_IMPORT = re.compile(r'"leaflet"\s*:')
RENDERER_PATH = Path(__file__).parent / "assets" / "map-renderer.js"


class MapNotFound(NotFound):
    code = "MAP_NOT_FOUND"


class LocationUnavailable(ArtifactError):
    code = "LOCATION_UNAVAILABLE"
    exit_code = 6


def fetch_map(map_id: str, opener=urllib.request.urlopen) -> dict:
    if not MAP_ID.fullmatch(map_id):
        raise ArtifactError("map_id must look like m_ followed by 12 lowercase hex digits")
    try:
        with opener(f"{LOCATION_URL}/maps/{map_id}", timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise MapNotFound("map not found or expired; run the location search again") from None
        raise LocationUnavailable("location service failed; retry later") from None
    except (OSError, ValueError):
        raise LocationUnavailable("location service is not reachable; check battuta-location") from None


def renderer_js() -> str:
    return RENDERER_PATH.read_text(encoding="utf-8")


def insert_map(html: str, slot: str, payload: dict, renderer: str) -> str:
    """Replace the slot's block (or add it), and keep one loader block per page."""
    if not SLOT.fullmatch(slot):
        raise ArtifactError("slot must be 1-32 lowercase letters, digits or hyphens")
    if "</script" in renderer.lower():
        raise ArtifactError("renderer must not contain a closing script tag")
    if not LEAFLET_IMPORT.search(html):
        raise ArtifactError("the artifact has no Leaflet import; initialize it with --vendor leaflet first")
    html = _place(html, f"battuta-map:{slot}", _slot_block(slot, payload))
    return _place(html, "battuta-map:loader", _loader_block(renderer))


def _place(html: str, name: str, block: str) -> str:
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    first, last = html.find(start), html.find(end)
    if first != -1 and last > first:
        return html[:first] + block + html[last + len(end):]
    placed = insert_before_body_end(html, block)
    if placed is None:
        raise ArtifactError("the page has no </body> tag to hold the map")
    return placed


def _slot_block(slot: str, payload: dict) -> str:
    attribution = "".join(f"<p>{escape(text)}</p>" for text in payload.get("attribution", []))
    # Escaping < > & keeps the JSON from closing its script element, whatever the place names say.
    data = (json.dumps(payload).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return (f"<!-- battuta-map:{slot}:start -->\n"
            f'<div class="battuta-map" data-slot="{slot}"></div>\n'
            f'<div class="battuta-map-attribution">{attribution}</div>\n'
            f'<script type="application/json" data-slot="{slot}">{data}</script>\n'
            f"<!-- battuta-map:{slot}:end -->")


def _loader_block(renderer: str) -> str:
    return f'<!-- battuta-map:loader:start -->\n<script type="module">{renderer}</script>\n<!-- battuta-map:loader:end -->'
