"""Drill discovery, AST validation, atomic authoring, and safe zip sync."""

from __future__ import annotations

import ast
import asyncio
import json
import math
import os
import re
import shutil
import stat
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from jinja2 import Environment, StrictUndefined, TemplateError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from battuta_herald.config import DEFAULT_UV_BIN, DRILL_ID_PATTERN, HeraldError
from battuta_herald.schemas import DrillKind, DrillManifest

Drillstatus = Literal["unprepared", "ready", "invalid"]

_BARE_TOML_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_VALID_KINDS: tuple[DrillKind, ...] = ("prompt", "script")


class DrillInfo(BaseModel):
    """Registered drill metadata, filesystem paths, and validation state."""

    model_config = ConfigDict(extra="forbid")

    drill_id: str
    kind: DrillKind | None = None
    status: Drillstatus
    description: str = ""
    params_schema: dict[str, Any] = Field(default_factory=dict)
    default_enabled: bool = True
    drill_dir: Path
    manifest_file: Path
    prompt_file: Path | None = None
    drill_file: Path | None = None
    pyproject_file: Path | None = None
    errors: list[str] = Field(default_factory=list)


def validate_invoke_ast(source: str) -> list[str]:
    """Validate that `source` defines a top-level `async def invoke(ctx, params)`."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"SyntaxError in drill.py at line {exc.lineno}: {exc.msg}"]

    invoke_defs = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "invoke"
    ]
    if not invoke_defs:
        return ["Missing top-level 'async def invoke(ctx, params)' function"]

    node = invoke_defs[-1]
    if not isinstance(node, ast.AsyncFunctionDef):
        return ["'invoke' must be defined as 'async def invoke(ctx, params)'"]

    errors: list[str] = []
    positional_count = len(node.args.posonlyargs) + len(node.args.args)
    if positional_count != 2:
        errors.append(
            f"'invoke' must accept exactly 2 positional arguments (ctx, params), found {positional_count}"
        )
    if any(default is None for default in node.args.kw_defaults):
        errors.append("'invoke' must not define required keyword-only arguments")
    return errors


def _validate_drill_id(drill_id: str) -> None:
    if not DRILL_ID_PATTERN.fullmatch(drill_id):
        raise HeraldError("invalid_drill_id", f"Invalid drill_id: {drill_id!r}")


def _validate_kind(kind: str) -> DrillKind:
    if kind not in _VALID_KINDS:
        raise HeraldError("invalid_drill_kind", f"Invalid drill kind: {kind!r}")
    return kind  # type: ignore[return-value]


def _format_toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def _format_toml_key(key: str) -> str:
    if _BARE_TOML_KEY_RE.fullmatch(key):
        return key
    return _format_toml_str(key)


def _format_toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise HeraldError("invalid_manifest", "Non-finite floats are not allowed in TOML")
        return repr(value)
    if isinstance(value, str):
        return _format_toml_str(value)
    if isinstance(value, list):
        items = ", ".join(_format_toml_value(item) for item in value)
        return f"[{items}]"
    if isinstance(value, dict):
        entries = ", ".join(
            f"{_format_toml_key(str(k))} = {_format_toml_value(v)}"
            for k, v in value.items()
        )
        return f"{{{entries}}}"
    raise HeraldError(
        "invalid_manifest",
        f"Unsupported value type in manifest/pyproject TOML: {type(value).__name__}",
    )


def _render_manifest_toml(manifest: DrillManifest) -> str:
    lines = [
        f"kind = {_format_toml_value(manifest.kind)}",
        f"description = {_format_toml_value(manifest.description)}",
        f"params_schema = {_format_toml_value(manifest.params_schema)}",
        f"default_enabled = {_format_toml_value(manifest.default_enabled)}",
        "",
    ]
    return "\n".join(lines)


def _render_pyproject_toml(drill_id: str, project_data: dict[str, Any] | None = None) -> str:
    data = dict(project_data) if project_data else {}
    project = dict(data.get("project") or {})
    project.setdefault("name", f"herald-drill-{drill_id}")
    project.setdefault("version", "0.1.0")
    project.setdefault("requires-python", ">=3.12,<3.13")
    project.setdefault("dependencies", [])
    deps = project["dependencies"]
    if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
        raise HeraldError("invalid_drill_update", "dependencies must be a list of strings")

    lines = ["[project]"]
    for key, val in project.items():
        if key == "dependencies":
            if val:
                lines.append("dependencies = [")
                for dep in val:
                    lines.append(f"  {_format_toml_value(dep)},")
                lines.append("]")
            else:
                lines.append("dependencies = []")
        else:
            lines.append(f"{_format_toml_key(str(key))} = {_format_toml_value(val)}")

    for section, section_val in data.items():
        if section == "project":
            continue
        if isinstance(section_val, dict):
            lines.append("")
            lines.append(f"[{_format_toml_key(str(section))}]")
            for k, v in section_val.items():
                lines.append(f"{_format_toml_key(str(k))} = {_format_toml_value(v)}")
    lines.append("")
    return "\n".join(lines)


def _starter_prompt(drill_id: str) -> str:
    return f"<!-- Prompt template for Herald drill '{drill_id}' -->\nEvaluate or deliver notification for this drill run.\n"


def _starter_drill_code() -> str:
    return (
        "from __future__ import annotations\n\n"
        "from typing import Any\n\n\n"
        "async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:\n"
        '    return {"status": "ok", "notify": False}\n'
    )


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_text(path: Path, content: str) -> None:
    _atomic_write_bytes(path, content.encode("utf-8"))


def _ensure_no_symlink_components(base: Path, target: Path) -> None:
    rel = target.relative_to(base)
    current = base
    for part in rel.parts:
        current = current / part
        if current.is_symlink():
            raise HeraldError("invalid_zip", f"Refusing to write through symlink: {current}")


def _validate_zip_member(dest: Path, info: zipfile.ZipInfo) -> PurePosixPath:
    mode = (info.external_attr >> 16) & 0o170000
    if mode == stat.S_IFLNK:
        raise HeraldError("invalid_zip", f"Symlink entries are not allowed in drill zip: {info.filename}")

    raw_name = info.filename
    if not raw_name or "\x00" in raw_name or "\\" in raw_name:
        raise HeraldError("invalid_zip", f"Unsafe zip entry path: {raw_name!r}")

    posix_path = PurePosixPath(raw_name)
    win_path = PureWindowsPath(raw_name)
    if (
        raw_name.startswith("/")
        or posix_path.is_absolute()
        or win_path.is_absolute()
        or win_path.drive
        or ".." in posix_path.parts
        or ".." in win_path.parts
    ):
        raise HeraldError("invalid_zip", f"Unsafe zip entry path: {raw_name!r}")

    if not posix_path.parts:
        raise HeraldError("invalid_zip", f"Empty zip entry path: {raw_name!r}")

    top_dir = posix_path.parts[0]
    if not DRILL_ID_PATTERN.fullmatch(top_dir):
        raise HeraldError("invalid_zip", f"Invalid top-level drill directory in zip: {top_dir!r}")

    if not info.is_dir() and len(posix_path.parts) < 2:
        raise HeraldError("invalid_zip", f"Zip file entry must live under a drill directory: {raw_name!r}")

    resolved_member = (dest / posix_path).resolve()
    if not resolved_member.is_relative_to(dest) or resolved_member == dest:
        raise HeraldError("invalid_zip", f"Zip entry escapes drills directory: {raw_name!r}")

    _ensure_no_symlink_components(dest, dest.joinpath(*posix_path.parts))
    return posix_path


def _kind_paths(drill_dir: Path, kind: DrillKind | None) -> tuple[Path | None, Path | None, Path | None]:
    prompt_file = drill_dir / "prompt.md"
    drill_file = drill_dir / "drill.py"
    pyproject_file = drill_dir / "pyproject.toml"
    if kind == "prompt":
        return prompt_file, None, None
    if kind == "script":
        return None, drill_file, pyproject_file
    return (
        prompt_file if prompt_file.exists() else None,
        drill_file if drill_file.exists() else None,
        pyproject_file if pyproject_file.exists() else None,
    )


class DrillRegistry:
    """In-memory and on-disk registry for Herald drills."""

    def __init__(
        self,
        drills_dir: Path,
        uv_bin: str = DEFAULT_UV_BIN,
        *,
        uv_timeout_seconds: float = 120.0,
    ) -> None:
        self.drills_dir = Path(drills_dir)
        self.uv_bin = uv_bin
        self._uv_timeout_seconds = uv_timeout_seconds
        self._drills: dict[str, DrillInfo] = {}
        self._lock = asyncio.Lock()
        self._jinja_env = Environment(undefined=StrictUndefined, autoescape=False)

    async def init_drill(
        self,
        drill_id: str,
        kind: DrillKind,
        description: str,
        dependencies: list[str] | None = None,
        params_schema: dict[str, Any] | None = None,
    ) -> DrillInfo:
        """Create a new drill directory with starter files and sync `uv` for script kinds."""
        _validate_drill_id(drill_id)
        validated_kind = _validate_kind(kind)

        async with self._lock:
            drill_dir = self.drills_dir / drill_id
            manifest_file = drill_dir / "manifest.toml"
            if manifest_file.exists() or (drill_dir.exists() and any(drill_dir.iterdir())):
                raise HeraldError("drill_exists", f"Drill '{drill_id}' already exists")

            manifest = DrillManifest(
                kind=validated_kind,
                description=description,
                params_schema=params_schema or {},
            )
            created_dir = not drill_dir.exists()
            drill_dir.mkdir(parents=True, exist_ok=True)
            try:
                _atomic_write_text(manifest_file, _render_manifest_toml(manifest))

                if validated_kind == "prompt":
                    _atomic_write_text(drill_dir / "prompt.md", _starter_prompt(drill_id))

                if validated_kind == "script":
                    (drill_dir / "templates").mkdir(exist_ok=True)
                    pyproject_text = _render_pyproject_toml(
                        drill_id,
                        {"project": {"dependencies": list(dependencies or [])}},
                    )
                    _atomic_write_text(drill_dir / "pyproject.toml", pyproject_text)
                    _atomic_write_text(drill_dir / "drill.py", _starter_drill_code())
                    await self._run_uv_sync(drill_dir)
            except BaseException:
                if created_dir:
                    shutil.rmtree(drill_dir, ignore_errors=True)
                raise

            prompt_file, drill_file, pyproject_file = _kind_paths(drill_dir, validated_kind)
            info = DrillInfo(
                drill_id=drill_id,
                kind=validated_kind,
                status="unprepared",
                description=manifest.description,
                params_schema=manifest.params_schema,
                default_enabled=manifest.default_enabled,
                drill_dir=drill_dir,
                manifest_file=manifest_file,
                prompt_file=prompt_file,
                drill_file=drill_file,
                pyproject_file=pyproject_file,
                errors=[],
            )
            self._drills[drill_id] = info
            return info

    async def update_drill(
        self,
        drill_id: str,
        *,
        prompt: str | None = None,
        code: str | None = None,
        dependencies: list[str] | None = None,
        description: str | None = None,
        params_schema: dict[str, Any] | None = None,
    ) -> DrillInfo:
        """Atomically update drill files on disk and mark the drill for preparation."""
        _validate_drill_id(drill_id)
        async with self._lock:
            drill_dir = self.drills_dir / drill_id
            manifest_file = drill_dir / "manifest.toml"
            if not manifest_file.is_file():
                raise HeraldError("drill_not_found", f"Drill '{drill_id}' not found")

            manifest = self._load_manifest(manifest_file)
            if prompt is not None and manifest.kind == "script":
                raise HeraldError("invalid_drill_update", "Cannot set prompt on a 'script' drill")
            if code is not None and manifest.kind == "prompt":
                raise HeraldError("invalid_drill_update", "Cannot set code on a 'prompt' drill")
            if dependencies is not None and manifest.kind == "prompt":
                raise HeraldError("invalid_drill_update", "Cannot set dependencies on a 'prompt' drill")

            if description is not None or params_schema is not None:
                updated_manifest = DrillManifest(
                    kind=manifest.kind,
                    description=manifest.description if description is None else description,
                    params_schema=manifest.params_schema if params_schema is None else params_schema,
                    default_enabled=manifest.default_enabled,
                )
                _atomic_write_text(manifest_file, _render_manifest_toml(updated_manifest))
                manifest = updated_manifest

            if prompt is not None:
                _atomic_write_text(drill_dir / "prompt.md", prompt)

            if code is not None:
                _atomic_write_text(drill_dir / "drill.py", code)

            if dependencies is not None:
                pyproject_file = drill_dir / "pyproject.toml"
                existing_data: dict[str, Any] = {}
                if pyproject_file.is_file():
                    try:
                        existing_data = tomllib.loads(pyproject_file.read_text(encoding="utf-8"))
                    except tomllib.TOMLDecodeError as exc:
                        raise HeraldError("invalid_pyproject", f"Invalid pyproject.toml: {exc}") from exc
                project_section = dict(existing_data.get("project") or {})
                project_section["dependencies"] = list(dependencies)
                existing_data["project"] = project_section
                _atomic_write_text(pyproject_file, _render_pyproject_toml(drill_id, existing_data))

            prompt_file, drill_file, pyproject_file = _kind_paths(drill_dir, manifest.kind)
            info = DrillInfo(
                drill_id=drill_id,
                kind=manifest.kind,
                status="unprepared",
                description=manifest.description,
                params_schema=manifest.params_schema,
                default_enabled=manifest.default_enabled,
                drill_dir=drill_dir,
                manifest_file=manifest_file,
                prompt_file=prompt_file,
                drill_file=drill_file,
                pyproject_file=pyproject_file,
                errors=[],
            )
            self._drills[drill_id] = info
            return info

    async def prepare_drill(self, drill_id: str) -> DrillInfo:
        """Validate manifest, prompt Jinja syntax, script AST, and sync `uv`; hot-register result."""
        _validate_drill_id(drill_id)
        async with self._lock:
            return await self._prepare_drill_locked(drill_id)

    async def _prepare_drill_locked(self, drill_id: str) -> DrillInfo:
        drill_dir = self.drills_dir / drill_id
        if not drill_dir.is_dir():
            self._drills.pop(drill_id, None)
            raise HeraldError("drill_not_found", f"Drill '{drill_id}' not found")

        manifest_file = drill_dir / "manifest.toml"
        errors: list[str] = []
        manifest: DrillManifest | None = None

        if not manifest_file.is_file():
            errors.append("Missing manifest.toml")
        else:
            try:
                manifest = self._load_manifest(manifest_file)
            except HeraldError as exc:
                errors.append(exc.message)

        kind = manifest.kind if manifest is not None else None
        description = manifest.description if manifest is not None else ""
        params_schema = manifest.params_schema if manifest is not None else {}
        default_enabled = manifest.default_enabled if manifest is not None else True

        if kind == "prompt":
            prompt_path = drill_dir / "prompt.md"
            if not prompt_path.is_file():
                errors.append("Missing prompt.md")
            else:
                try:
                    prompt_text = prompt_path.read_text(encoding="utf-8")
                    self._jinja_env.parse(prompt_text)
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append(f"Failed to read prompt.md: {exc}")
                except TemplateError as exc:
                    errors.append(f"Invalid Jinja2 syntax in prompt.md: {exc}")

        if kind == "script":
            for template_path in sorted((drill_dir / "templates").glob("*.j2")):
                try:
                    self._jinja_env.parse(template_path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append(f"Failed to read templates/{template_path.name}: {exc}")
                except TemplateError as exc:
                    errors.append(f"Invalid Jinja2 syntax in templates/{template_path.name}: {exc}")

            pyproject_path = drill_dir / "pyproject.toml"
            pyproject_valid = False
            if not pyproject_path.is_file():
                errors.append("Missing pyproject.toml")
            else:
                try:
                    tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
                    pyproject_valid = True
                except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                    errors.append(f"Invalid pyproject.toml: {exc}")

            drill_path = drill_dir / "drill.py"
            if not drill_path.is_file():
                errors.append("Missing drill.py")
            else:
                try:
                    source = drill_path.read_text(encoding="utf-8")
                    errors.extend(validate_invoke_ast(source))
                except (OSError, UnicodeDecodeError) as exc:
                    errors.append(f"Failed to read drill.py: {exc}")

            if pyproject_valid:
                try:
                    await self._run_uv_sync(drill_dir)
                except HeraldError as exc:
                    errors.append(exc.message)

        prompt_file, drill_file, pyproject_file = _kind_paths(drill_dir, kind)
        info = DrillInfo(
            drill_id=drill_id,
            kind=kind,
            status="ready" if not errors else "invalid",
            description=description,
            params_schema=params_schema,
            default_enabled=default_enabled,
            drill_dir=drill_dir,
            manifest_file=manifest_file,
            prompt_file=prompt_file,
            drill_file=drill_file,
            pyproject_file=pyproject_file,
            errors=errors,
        )
        self._drills[drill_id] = info
        return info

    async def sync_drills(
        self,
        *,
        zip_path: Path | None = None,
        drill_id: str | None = None,
        preserve_existing: bool = False,
    ) -> list[DrillInfo]:
        """Safely unpack `zip_path` if provided, rescan disk, prepare, and hot-register.

        With `preserve_existing`, archive drills whose directory already exists are neither
        written nor prepared; they are returned as absent from the result.
        """
        if drill_id is not None:
            _validate_drill_id(drill_id)

        async with self._lock:
            preserved: frozenset[str] = frozenset()
            if zip_path is not None:
                preserved = self._safe_extract_zip(Path(zip_path), preserve_existing=preserve_existing)

            if drill_id is not None:
                if drill_id in preserved:
                    return []
                info = await self._prepare_drill_locked(drill_id)
                return [info]

            self.drills_dir.mkdir(parents=True, exist_ok=True)
            discovered: list[str] = []
            for entry in sorted(self.drills_dir.iterdir(), key=lambda p: p.name):
                if not entry.is_dir():
                    continue
                if entry.name.startswith("_") or entry.name.startswith("."):
                    continue
                if not DRILL_ID_PATTERN.fullmatch(entry.name):
                    continue
                discovered.append(entry.name)

            discovered_set = set(discovered)
            for existing_id in list(self._drills):
                if existing_id not in discovered_set:
                    self._drills.pop(existing_id, None)

            results: list[DrillInfo] = []
            for pid in discovered:
                if pid in preserved:
                    continue
                results.append(await self._prepare_drill_locked(pid))
            return results

    def list_drills(self) -> list[DrillInfo]:
        """Return all registered drills sorted by `drill_id`."""
        return sorted(self._drills.values(), key=lambda item: item.drill_id)

    def get_drill(self, drill_id: str) -> DrillInfo | None:
        """Return the registered `DrillInfo` for `drill_id`, if present."""
        return self._drills.get(drill_id)

    async def remove_drill(self, drill_id: str) -> None:
        """Unregister `drill_id` and delete its directory from disk."""
        _validate_drill_id(drill_id)
        async with self._lock:
            drill_dir = self.drills_dir / drill_id
            existed = drill_id in self._drills or drill_dir.exists()
            if not existed:
                raise HeraldError("drill_not_found", f"Drill '{drill_id}' not found")
            self._drills.pop(drill_id, None)
            if drill_dir.exists():
                shutil.rmtree(drill_dir)

    def render_prompt(self, drill_id: str, context: dict[str, Any]) -> str:
        """Read `prompt.md` fresh from disk and render it with `StrictUndefined`."""
        drill = self._drills.get(drill_id)
        if drill is None:
            raise HeraldError("drill_not_found", f"Drill '{drill_id}' is not registered")
        if drill.status != "ready":
            raise HeraldError(
                "drill_not_ready",
                f"Drill '{drill_id}' is not ready (status={drill.status})",
            )
        if drill.prompt_file is None or not drill.prompt_file.is_file():
            raise HeraldError("prompt_missing", f"Drill '{drill_id}' has no prompt.md")

        try:
            template_text = drill.prompt_file.read_text(encoding="utf-8")
            return self._jinja_env.from_string(template_text).render(context)
        except (OSError, UnicodeDecodeError, TemplateError) as exc:
            raise HeraldError(
                "prompt_render_error",
                f"Failed to render prompt for '{drill_id}': {exc}",
            ) from exc

    def _load_manifest(self, manifest_file: Path) -> DrillManifest:
        try:
            raw = tomllib.loads(manifest_file.read_text(encoding="utf-8"))
            return DrillManifest.model_validate(raw)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as exc:
            raise HeraldError("invalid_manifest", f"Invalid manifest.toml: {exc}") from exc

    def _safe_extract_zip(self, zip_path: Path, *, preserve_existing: bool = False) -> frozenset[str]:
        """Extract archive members after validating all of them; return the preserved drill ids."""
        if not zip_path.is_file():
            raise HeraldError("invalid_zip", f"Drill zip not found: {zip_path}")

        self.drills_dir.mkdir(parents=True, exist_ok=True)
        dest = self.drills_dir.resolve()

        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                entries: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
                for info in zf.infolist():
                    posix_path = _validate_zip_member(dest, info)
                    entries.append((info, posix_path))

                archive_ids = {posix_path.parts[0] for _, posix_path in entries}
                preserved = frozenset(
                    drill_id
                    for drill_id in archive_ids
                    if preserve_existing and (dest / drill_id).exists()
                )
                for info, posix_path in entries:
                    if posix_path.parts[0] in preserved:
                        continue
                    target = dest.joinpath(*posix_path.parts)
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        data = zf.read(info.filename)
                        _atomic_write_bytes(target, data)
                return preserved
        except HeraldError:
            raise
        except (OSError, zipfile.BadZipFile) as exc:
            raise HeraldError("invalid_zip", f"Invalid drill zip '{zip_path}': {exc}") from exc

    async def _run_uv_sync(self, drill_dir: Path) -> None:
        try:
            proc = await asyncio.create_subprocess_exec(
                self.uv_bin,
                "sync",
                "--project",
                str(drill_dir),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            raise HeraldError("uv_sync_failed", f"Failed to run '{self.uv_bin} sync': {exc}") from exc

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(),
                timeout=self._uv_timeout_seconds,
            )
        except TimeoutError as exc:
            proc.kill()
            await proc.communicate()
            raise HeraldError(
                "uv_sync_timeout",
                f"uv sync timed out after {self._uv_timeout_seconds}s for {drill_dir.name}",
            ) from exc

        if proc.returncode != 0:
            detail = (stderr or stdout or b"").decode("utf-8", errors="replace").strip()
            raise HeraldError(
                "uv_sync_failed",
                f"uv sync failed for {drill_dir.name} (exit {proc.returncode}): {detail}",
            )
