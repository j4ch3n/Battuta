"""Read-only HTTP surface. Startup checks the schema but never migrates it."""

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from fastapi import FastAPI, HTTPException
from jinja2 import Environment, PackageLoader, select_autoescape
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.responses import FileResponse
from sse_starlette import EventSourceResponse

from .config import database_path, public_domain
from .files import HiddenPathError, SourceResponse, open_source
from .events import CatalogEvents
from .markdown import render_markdown
from .palette import project_colour
from .public import public_url
from .registry import ArtifactError, Registry


def catalog_timestamp(value) -> float:
    """Missing or invalid dates sort after dated work, consistently in UTC."""
    try:
        date = datetime.fromisoformat(value)
        return date.replace(tzinfo=date.tzinfo or timezone.utc).timestamp()
    except (TypeError, ValueError, OverflowError):
        return float("-inf")


def catalog_date(value) -> str:
    """Use a stable UTC calendar date, including before JavaScript is available."""
    stamp = catalog_timestamp(value)
    if stamp == float("-inf"):
        return "Date unavailable"
    date = datetime.fromtimestamp(stamp, timezone.utc)
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    return f"{date.day} {months[date.month - 1]} {date.year}"


def catalog_project(row: dict) -> str | None:
    if row.get("project"):
        return row["project"]
    # Older registrations have no project metadata but point into a project-owned
    # workspace. Derive only its label, never publish the private source path.
    try:
        relative = Path(row["source_root"]).relative_to(Path.home() / ".battuta/projects")
        if len(relative.parts) > 1:
            return relative.parts[0]
    except ValueError:
        pass
    return None


SITE_DIR = "_build/site"


def app_site_file(files: dict, path: str) -> str | None:
    """The stored site file an app URL serves: an exact file, else the SPA shell for an extensionless deep link."""
    if path and f"{SITE_DIR}/{path}" in files:
        return f"{SITE_DIR}/{path}"
    if not PurePosixPath(path).suffix and f"{SITE_DIR}/index.html" in files:
        return f"{SITE_DIR}/index.html"
    return None


def catalog_groups(artifacts: list[dict]) -> list[dict]:
    groups = {}
    for artifact in artifacts:
        key = artifact["project"] or ""
        groups.setdefault(key, {"key": key, "name": key or "Unassigned", "artifacts": []})["artifacts"].append(artifact)
    for group in groups.values():
        group["artifacts"].sort(key=lambda item: (-catalog_timestamp(item["updated_at"]), item["slug"]))
    return sorted(groups.values(), key=lambda group: (group["name"].lower(), group["key"]))


def create_app(path: Path | None = None) -> FastAPI:
    registry = Registry(path if path is not None else database_path())
    templates = Environment(loader=PackageLoader("battuta_artifacts", "templates"), autoescape=select_autoescape())
    templates.filters["catalog_date"] = catalog_date
    events = CatalogEvents(registry.path)

    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(registry.check_schema)
        await events.start()
        try:
            yield
        finally:
            await events.stop()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def catalog_url(row: dict) -> str:
        # A public app is served only from its public host; the local service has no files for it.
        if row["kind"] == "app" and row["is_public"]:
            return public_url(row, public_domain())
        return f"/artifacts/a/{row['slug']}/"

    def catalog():
        rows = [{**{key: row[key] for key in ("slug", "title", "description", "format", "revision", "updated_at")},
                 "project": catalog_project(row),
                 "url": catalog_url(row)} for row in registry.list(published_only=True)]
        return [{**row, "colour": project_colour(row["project"])} for row in rows]

    @app.get("/artifacts/")
    def index():
        artifacts = catalog()
        return HTMLResponse(templates.get_template("index.html").render(artifacts=artifacts, groups=catalog_groups(artifacts)),
                            headers={"Cache-Control": "no-store"})

    @app.get("/artifacts/catalog")
    def catalog_json():
        return JSONResponse({"artifacts": catalog()}, headers={"Cache-Control": "no-store"})

    @app.get("/artifacts/catalog.js")
    def catalog_script():
        return FileResponse(Path(__file__).parent / "assets/catalog.js", media_type="text/javascript",
                             headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    def packaged(name: str, media: str):
        return FileResponse(Path(__file__).parent / "assets" / name, media_type=media,
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/artifacts/catalog.css")
    def catalog_styles():
        return packaged("catalog.css", "text/css")

    @app.get("/artifacts/theme.css")
    def theme_styles():
        return packaged("theme.css", "text/css")

    @app.get("/artifacts/favicon.ico")
    def favicon_icon():
        return packaged("favicon.ico", "image/vnd.microsoft.icon")

    @app.get("/artifacts/favicon.svg")
    def favicon_svg():
        return packaged("favicon.svg", "image/svg+xml")

    @app.get("/artifacts/apple-touch-icon.png")
    def apple_touch_icon():
        return packaged("apple-touch-icon.png", "image/png")

    @app.get("/artifacts/battuta-symbol.svg")
    def battuta_symbol():
        return packaged("battuta-symbol.svg", "image/svg+xml")

    @app.get("/artifacts/battuta-artifacts-logo.svg")
    def battuta_logo():
        return packaged("battuta-artifacts-logo.svg", "image/svg+xml")

    @app.get("/artifacts/events")
    async def catalog_events():
        return EventSourceResponse(events.stream(), ping=15, send_timeout=30, headers={"Cache-Control": "no-store"})

    def error_page(heading: str, message: str):
        return HTMLResponse(templates.get_template("error.html").render(heading=heading, message=message),
                            status_code=404, headers={"Cache-Control": "no-store"})

    def not_found():
        return error_page("Nothing here to read",
                          "This link doesn't point to a published work. It may be mistyped, or the work may have "
                          "been withdrawn.")

    @app.exception_handler(404)
    async def unmatched(request, error):
        # Unknown routes and rejected fonts get the same page as unknown works.
        return not_found()

    def hidden():
        return error_page("Hidden files stay hidden",
                          "Files whose names start with a dot are never shared from an artifact.")

    @app.get("/artifacts/a/{slug}/")
    @app.get("/artifacts/a/{slug}/{path:path}")
    def artifact(slug: str, path: str = ""):
        if any(part.startswith(".") for part in path.split("/")):
            return hidden()
        try:
            item = registry.get(slug)
            serving = item["serving"]
            if serving is None:
                return not_found()
            if item["kind"] == "app":
                selected = app_site_file(serving["files"], path)
                if selected is None:
                    return not_found()
                return SourceResponse(open_source(serving["root"], selected), serving["files"][selected])
            selected = path or serving["entry_path"]
            if selected not in serving["files"]:
                return not_found()
            if not path and "/" in selected:
                return RedirectResponse(f"/artifacts/a/{slug}/{quote(selected)}", headers={"Cache-Control": "no-store"})
            # Snapshots are plain copies, so no project link is followed while serving.
            source = open_source(serving["root"], selected)
            if Path(selected).suffix.lower() in (".md", ".markdown"):
                with source:
                    try:
                        rendered, headings = render_markdown(source.read())
                    except UnicodeDecodeError as exc:
                        raise HTTPException(422, "Markdown must use UTF-8 encoding") from exc
                project = catalog_project(item)
                page = templates.get_template("markdown.html").render(
                    title=item["title"], description=item["description"], updated_at=item["updated_at"],
                    project=project, colour=project_colour(project), content=rendered,
                    headings=headings if len(headings) >= 3 else [])
                return HTMLResponse(page,
                                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
            return SourceResponse(source, serving["files"][selected])
        except HiddenPathError:
            return hidden()
        except (ArtifactError, OSError):
            return not_found()

    return app
