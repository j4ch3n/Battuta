"""Generate a minimal, vendor-selected HTML starter in an explicitly owned project."""

import json
import os
import re
import shutil
from pathlib import Path

from battuta_project.registry import ProjectRegistry
from jinja2 import Environment, StrictUndefined
from markupsafe import Markup
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from . import runner
from .files import open_source
from .gateways import check_visibility, load_gateways, resource_path
from .models import Metadata, assemble_files, relative_path
from .palette import project_colour
from .registry import ArtifactError, Conflict, validate_subdomain
from .vendors import Vendor, import_map, select_vendors

AUTHORING = Path(__file__).parent / "authoring"
STARTER_ROOT = Path(__file__).parent / "starter"
APP_STARTER = Path(__file__).parent / "starters" / "app"
GATEWAY_STARTERS = Path(__file__).parent / "starters"  # starters/<gateway>/ holds app files only that gateway needs.
APP_EXCLUDED = frozenset({"node_modules", ".cloudflare", ".tanstack", ".battuta", "dist"})
WORKER_NAME = re.compile(r"^battuta-app-[a-z0-9]+(?:-[a-z0-9]+)*$")


class BundleFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str
    purpose: str = Field(min_length=1)
    serve: StrictBool

    @field_validator("path")
    @classmethod
    def safe_path(cls, value):
        if value == "file-meta.json":
            raise ValueError("The package descriptor is not an artifact file.")
        return relative_path(value)

    @field_validator("purpose")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("File purpose must not be blank.")
        return value


class Bundle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry: str
    files: list[BundleFile] = Field(min_length=1)


def _resource(root: Path, path: str) -> bytes:
    try:
        with open_source(str(root.absolute()), path) as source:
            return source.read()
    except OSError as exc:
        raise ArtifactError(f"Starter resource is unavailable: {path}") from exc


def _style(vendor: Vendor) -> bytes:
    root = Path(__file__).parent / "authoring"
    imports = "".join(f'@import url("{url}");\n' for url in vendor.stylesheets)
    return (imports + ("\n" if imports else "")).encode() + _resource(root, vendor.style)


THEME_FILES = (
    BundleFile(path="theme.css", purpose="Shared artifact theme: colours, type and article styles.", serve=True),
)
ICON_FILES = (
    BundleFile(path="favicon.svg", purpose="Battuta B icon for browser tabs.", serve=True),
    BundleFile(path="favicon.ico", purpose="Battuta B icon fallback for browsers without SVG icons.", serve=True),
    BundleFile(path="apple-touch-icon.png", purpose="Battuta B icon for home screens.", serve=True),
)


def _notice(vendors: tuple[Vendor, ...]) -> bytes:
    root = Path(__file__).parent / "authoring"
    sections = ["Third-party dependencies\n"]
    included = set()
    for vendor in vendors:
        sections.append(f"{vendor.name} {vendor.version}\nSource: {vendor.source}\n")
        for license_path in vendor.licenses:
            if license_path not in included:
                sections.append(_resource(root, license_path).decode("utf-8").strip() + "\n")
                included.add(license_path)
    return "\n".join(sections).encode()


def load_bundle(vendors: tuple[str, ...], *, starter: Path | None = None):
    if not vendors:
        raise ArtifactError("Select at least one vendor.")
    resolved = select_vendors(vendors)
    root = starter or Path(__file__).parent / "starter"
    try:
        with open_source(str(root.absolute()), "file-meta.json") as source:
            bundle = Bundle.model_validate_json(source.read())
    except OSError as exc:
        raise ArtifactError("Starter is unavailable.") from exc
    paths = [entry.path for entry in bundle.files]
    if bundle.entry != "index.html" or len(set(paths)) != len(paths) or not any(
            entry.path == bundle.entry and entry.serve for entry in bundle.files):
        raise ArtifactError("Invalid starter entry or duplicate paths.")
    inventory = {str(path.relative_to(root)) for path in root.rglob("*") if not path.is_dir()}
    if inventory != {*paths, "file-meta.json"} or any(path.is_symlink() for path in root.rglob("*")):
        raise ArtifactError("Starter inventory does not match its descriptor.")
    contents = {}
    for entry in bundle.files:
        contents[entry.path] = _resource(root, entry.path)
    extension_files = [
        BundleFile(path=f"vendor/{vendor.name}.css", purpose=f"{vendor.name} display styles.", serve=True)
        for vendor in resolved
    ]
    contents.update({entry.path: _style(vendor) for entry, vendor in zip(extension_files, resolved, strict=True)})
    # Bundles keep their own copy of the theme so later redesigns never restyle published work.
    assets = Path(__file__).parent / "assets"
    contents.update({entry.path: _resource(assets, entry.path) for entry in (*THEME_FILES, *ICON_FILES)})
    contents["NOTICE.txt"] = _notice(resolved)
    notice = BundleFile(path="NOTICE.txt", purpose="Selected dependency provenance and licenses.", serve=False)
    files = [*bundle.files, *THEME_FILES, *ICON_FILES, notice, *extension_files]
    return Bundle(entry=bundle.entry, files=files), contents


def open_directory(path: Path):
    """Pin every ancestor without following links, including during creation."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open("/", flags)
    try:
        for part in path.absolute().parts[1:]:
            child = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def app_worker_name(slug: str) -> str:
    worker_name = f"battuta-app-{slug}"
    if len(worker_name) > 63 or not WORKER_NAME.match(worker_name):
        raise ArtifactError(f"App slug {slug!r} yields a Worker name that is invalid or longer than 63 characters.")
    return worker_name


def _overlay_files(name: str) -> dict[str, bytes]:
    """Files of a starters/<name>/ overlay, copied only when the app selects that gateway or option."""
    root = GATEWAY_STARTERS / name
    if not root.is_dir():
        return {}
    contents = {}
    for dirpath, _, filenames in os.walk(root):
        for filename in filenames:
            source = Path(dirpath, filename)
            if source.is_symlink():
                raise ArtifactError(f"Starter file must not be a link: {source.name}")
            contents[source.relative_to(root).as_posix()] = source.read_bytes()
    return contents


def _app_files(project: str, vendors: tuple[Vendor, ...], gateways: tuple[str, ...],
               database: bool = False, storage: bool = False, signups: bool = False) -> dict[str, bytes]:
    """The app starter with the project colour, shared theme and fonts, gateway types and vendor styles."""
    contents = {}
    for dirpath, dirnames, filenames in os.walk(APP_STARTER):
        dirnames[:] = [name for name in dirnames if name not in APP_EXCLUDED]
        for filename in filenames:
            source = Path(dirpath, filename)
            if source.is_symlink():
                raise ArtifactError(f"Starter file must not be a link: {source.name}")
            contents[source.relative_to(APP_STARTER).as_posix()] = source.read_bytes()
    colour = project_colour(project)
    contents["src/theme.css"] = _resource(Path(__file__).parent / "assets", "theme.css")
    contents["public/fonts.js"] = _resource(STARTER_ROOT, "fonts.js")
    contents["public/favicon.svg"] = _resource(Path(__file__).parent / "assets", "favicon.svg")
    contents["src/project.css"] = f":root {{ --paint: {colour['paint']}; --ink: {colour['ink']}; }}\n".encode()
    catalog = load_gateways()
    for gateway in gateways:
        contents[f"src/gateways/{gateway}.d.ts"] = resource_path(catalog[gateway].types).read_bytes()
        contents.update(_overlay_files(gateway))
    if database:
        contents.update(_overlay_files("database"))
    if signups:  # Adds migrations/0002_sign_ups.sql beside the database starter's 0001_init.sql.
        contents.update(_overlay_files("signups"))
    if storage:
        contents.update(_overlay_files("storage"))
        if "auth" in gateways:  # Both overlays add a route; the combined route tree follows the storage tree.
            contents.update(_overlay_files("storage-auth"))
    for vendor in vendors:
        contents[f"src/vendor/{vendor.name}.css"] = _resource(AUTHORING, vendor.style)
        for license_path in vendor.licenses:
            contents[f"public/licenses/{Path(license_path).name}"] = _resource(AUTHORING, license_path)
    contents["src/styles.css"] = _import_vendor_styles(contents["src/styles.css"].decode(), vendors)
    return contents


def _import_vendor_styles(styles: str, vendors: tuple[Vendor, ...]) -> bytes:
    """CSS @import is only valid before other rules, so vendor imports follow the starter's import block."""
    lines = styles.splitlines(keepends=True)
    position = max((index + 1 for index, line in enumerate(lines) if line.startswith("@import")), default=0)
    lines[position:position] = [f'@import "./vendor/{vendor.name}.css";\n' for vendor in vendors]
    return "".join(lines).encode()


def _install_app(directory: Path, vendors: tuple[Vendor, ...]) -> None:
    """Install before registering so a failed install leaves no registry row to clean up."""
    if vendors:
        packages = [f"{vendor.npm}@{vendor.version}" for vendor in vendors]
        runner.run(["pnpm", "add", "--save-exact", *packages], cwd=directory, step="pnpm add")
    else:
        runner.run(["pnpm", "install", "--frozen-lockfile"], cwd=directory, step="pnpm install")


def initialize(store, *, project: str, name: str, slug: str, title: str, description: str, vendors: tuple[str, ...],
               starter: Path | None = None, kind: str = "static", gateways: tuple[str, ...] = (),
               subdomain: str | None = None, database: bool = False, storage: bool = False,
               signups: bool = False) -> dict:
    metadata = Metadata(slug=slug, title=title, description=description)
    Metadata(slug=name, title=title, description=description)
    worker_name = app_worker_name(slug) if kind == "app" else None
    if subdomain is not None:
        validate_subdomain(subdomain)
    check_visibility(gateways, public=subdomain is not None)
    if database and kind != "app":
        raise ArtifactError("--database requires an app.")
    if storage and kind != "app":
        raise ArtifactError("--storage requires an app.")
    if signups and (kind != "app" or not database):
        raise ArtifactError("--signups requires an app with --database.")
    store.check_schema()
    owner = ProjectRegistry().load(project)
    resolved = select_vendors(vendors)
    if kind == "app":
        # App sources keep their dotfiles (.npmrc), which the served-file validator rejects, so they are not BundleFiles.
        contents = _app_files(project, resolved, gateways, database, storage, signups)
        entry_path, paths = "package.json", sorted(contents)
        files = [{"path": path, "purpose": "App source file.", "serve": False} for path in paths]
    else:
        bundle, contents = load_bundle(vendors, starter=starter)
        entry_path, paths = bundle.entry, [entry.path for entry in bundle.files]
        files = [entry.model_dump() for entry in bundle.files]
        mapping = import_map(resolved)
        serialized_map = json.dumps(mapping, separators=(",", ":")).replace("<", "\\u003c")
        contents[bundle.entry] = Environment(autoescape=True, undefined=StrictUndefined).from_string(
            contents[bundle.entry].decode("utf-8")).render(
                title=title,
                description=description,
                import_map=Markup(serialized_map),
                stylesheets=[f"vendor/{vendor.name}.css" for vendor in resolved],
                colour=project_colour(project),
            ).encode("utf-8")
        contents["vendor/importmap.json"] = json.dumps(mapping, indent=2).encode() + b"\n"
    if any(item["slug"] == slug or (item["project"], item["name"]) == (project, name) for item in store.list()):
        raise Conflict("Artifact identity is already registered.")
    directory = owner.root / "artifacts" / name
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    project_fd = open_directory(owner.root)
    try:
        try:
            os.mkdir("artifacts", dir_fd=project_fd)
        except FileExistsError:
            pass
        artifacts_fd = os.open("artifacts", flags, dir_fd=project_fd)
    finally:
        os.close(project_fd)
    try:
        # Exclusive mkdir is the concurrency boundary: never clean up another invocation.
        os.mkdir(name, dir_fd=artifacts_fd)
        try:
            target_fd = os.open(name, flags, dir_fd=artifacts_fd)
            try:
                for path in paths:
                    parent_fd = os.dup(target_fd)
                    try:
                        parts = path.split("/")
                        for part in parts[:-1]:
                            try:
                                os.mkdir(part, dir_fd=parent_fd)
                            except FileExistsError:
                                pass
                            child = os.open(part, flags, dir_fd=parent_fd)
                            os.close(parent_fd)
                            parent_fd = child
                        descriptor = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                             0o644, dir_fd=parent_fd)
                        with os.fdopen(descriptor, "wb") as output:
                            output.write(contents[path])
                    finally:
                        os.close(parent_fd)
                if kind == "app":
                    _install_app(directory, resolved)
                    mapping = {"source_root": str(directory), "entry_path": entry_path, "format": "html",
                               "files": {}, "source_files": {entry_path: entry_path}}
                else:
                    served = tuple(entry.path for entry in bundle.files if entry.serve and entry.path != entry_path)
                    mapping = assemble_files(directory, entry_path, served, project=project)
                item = store.register(**metadata.model_dump(), **mapping, status="draft", template=None,
                                       project=project, name=name, kind=kind, gateways=list(gateways),
                                       worker_name=worker_name, subdomain=subdomain,
                                       is_public=subdomain is not None, has_database=database,
                                       has_storage=storage)
            finally:
                os.close(target_fd)
        except BaseException:
            # rmtree's fd-relative implementation does not follow swapped symlinks.
            shutil.rmtree(name, dir_fd=artifacts_fd)
            raise
    finally:
        os.close(artifacts_fd)
    selected = set(vendors)
    if kind == "app":
        guidance = ("App draft initialized from the starter with the selected packages installed. "
                    "Author package.json, src/ and public/ in the working folder. ")
    else:
        guidance = ("Draft initialized with local extension CSS, which may fetch upstream CSS/fonts eagerly. "
                    "JavaScript remains available through the import map "
                    "until you author an import. Use the artifacts skill for lifecycle and dependency guidance. ")
    result = {"artifact": item, "directory": str(directory), "files": files,
              "vendors": [vendor.summary(selected=vendor.name in selected) for vendor in resolved],
              "guidance": guidance + f"Status: draft — not publicly visible. Publish when ready: battuta-artifact "
                                     f"publish --project {project} --artifact {name}"}
    if kind == "app":
        result.update(kind=kind, gateways=list(gateways), worker_name=worker_name, subdomain=subdomain,
                      has_database=database, has_storage=storage)
    return result


def file_tree(entries: list[dict]) -> str:
    tree = {}
    for entry in entries:
        branch = tree
        parts = entry["path"].split("/")
        for part in parts[:-1]:
            branch = branch.setdefault(part, {})
        branch[parts[-1]] = entry["purpose"]
    lines = []
    def visit(branch, prefix=""):
        for index, (name, value) in enumerate(branch.items()):
            last = index == len(branch) - 1
            lines.append(prefix + ("└── " if last else "├── ") + name + ("/" if isinstance(value, dict) else f" — {value}"))
            if isinstance(value, dict):
                visit(value, prefix + ("    " if last else "│   "))
    visit(tree)
    return "\n".join(lines)
