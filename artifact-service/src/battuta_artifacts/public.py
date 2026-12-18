"""Public artifact checks and the in-memory asset set uploaded to the public Worker."""

from __future__ import annotations

import html
import json
import os
from pathlib import Path

from .html_insert import insert_before_body_end
from .registry import ArtifactError

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_FILES = 20_000
HTML_SUFFIXES = (".html", ".htm")
# One Cloudflare Web Analytics site for public static pages and public apps; each is told apart by hostname.
RUM_TOKEN_VAR = "BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN"
MARKDOWN_SUFFIXES = (".md", ".markdown")


def _is_html(path: str) -> bool:
    return path.lower().endswith(HTML_SUFFIXES)


def _read_html(source: Path, slug: str) -> str:
    try:
        return source.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArtifactError(f"Public HTML file is not UTF-8 in {slug}: {source.name}") from exc


def check_publishable(version: dict) -> None:
    if version["format"] == "markdown":
        raise ArtifactError("Markdown artifacts can't be public; publish without --public.")
    if version["entry_path"] != "index.html":
        raise ArtifactError("Public artifacts must have index.html as their entry.")
    root = Path(version["root"])
    for path in version["files"]:
        if path.lower().endswith(MARKDOWN_SUFFIXES):
            raise ArtifactError("Markdown artifacts can't be public; publish without --public.")
        source = root / path
        if source.stat().st_size > MAX_FILE_BYTES:
            raise ArtifactError(f"Public file is larger than 25 MiB: {path}")
        if _is_html(path) and insert_before_body_end(_read_html(source, path), "") is None:
            raise ArtifactError(f"Public HTML file has no closing body tag: {path}")


def host_label(item: dict) -> str:
    return item["subdomain"]


def beacon(token: str) -> str:
    attribute = html.escape(json.dumps({"token": token}), quote=True)
    return (f'<script defer src="https://static.cloudflareinsights.com/beacon.min.js" '
            f"data-cf-beacon='{attribute}'></script>")


def app_rum_token() -> str:
    if token := os.environ.get(RUM_TOKEN_VAR, "").strip():
        return token
    raise ArtifactError(f"{RUM_TOKEN_VAR} is required to build a public app")


def with_beacon(page: str, token: str, where: str) -> str:
    spliced = insert_before_body_end(page, beacon(token))
    if spliced is None:
        raise ArtifactError(f"Public HTML file has no closing body tag in {where}")
    return spliced


def build_assets(items: list[dict], rum_token: str) -> dict[str, bytes]:
    if sum(len(item["serving"]["files"]) for item in items) > MAX_FILES:
        raise ArtifactError(f"Too many public files; the limit is {MAX_FILES}.")
    assets: dict[str, bytes] = {}
    for item in items:
        root = Path(item["serving"]["root"])
        prefix = host_label(item)
        for path in item["serving"]["files"]:
            source = root / path
            if _is_html(path):
                page = with_beacon(_read_html(source, item["slug"]), rum_token, f"{item['slug']}: {path}")
                assets[f"/{prefix}/{path}"] = page.encode("utf-8")
            else:
                with open(source, "rb") as file:
                    assets[f"/{prefix}/{path}"] = file.read()
    return assets


def public_url(item: dict, domain: str) -> str:
    return f"https://{item['subdomain']}.{domain}/"
