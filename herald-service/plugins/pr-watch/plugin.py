"""Herald script plugin that watches GitHub PR checks via the `gh` CLI."""

from __future__ import annotations

import json
from typing import Any

_PENDING_BUCKETS = {"pending"}
_PENDING_STATES = {"PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"}
_AUTH_HINTS = ("auth login", "authentication", "not logged in", "bad credentials", "401", "token")


def _is_pending(check: dict[str, Any]) -> bool:
    bucket = str(check.get("bucket") or "").strip().lower()
    if bucket in _PENDING_BUCKETS:
        return True
    state = str(check.get("state") or "").strip().upper()
    return state in _PENDING_STATES


def _error_code_for_stderr(stderr: str) -> str:
    lowered = stderr.lower()
    if any(hint in lowered for hint in _AUTH_HINTS):
        return "gh_auth_error"
    return "gh_failed"


async def invoke(ctx: Any, params: dict[str, Any]) -> dict[str, Any]:
    """Poll `gh pr checks` and return `notify=True, stop=True` once all checks finish."""
    cmd: list[str] = ["gh", "pr", "checks"]
    pr_ref = params.get("pr")
    if pr_ref is not None and str(pr_ref).strip():
        cmd.append(str(pr_ref).strip())
    repo = params.get("repo")
    if repo is not None and str(repo).strip():
        cmd.extend(["--repo", str(repo).strip()])
    if params.get("required_only"):
        cmd.append("--required")
    cmd.extend(["--json", "bucket,name,state,link,workflow"])

    try:
        res = await ctx.run_cmd(cmd)
    except OSError as exc:
        return {
            "status": "error",
            "error_code": "gh_missing",
            "message": f"Failed to execute gh CLI: {exc}",
        }

    if res.returncode not in (0, 8):
        detail = (res.stderr or res.stdout or f"gh pr checks exited with code {res.returncode}").strip()
        return {
            "status": "error",
            "error_code": _error_code_for_stderr(detail),
            "message": detail,
        }

    try:
        parsed = json.loads(res.stdout or "[]")
    except json.JSONDecodeError as exc:
        return {
            "status": "error",
            "error_code": "gh_invalid_output",
            "message": f"Invalid JSON from gh pr checks: {exc}",
        }

    if not isinstance(parsed, list):
        return {
            "status": "error",
            "error_code": "gh_invalid_output",
            "message": f"Expected JSON list from gh pr checks, got {type(parsed).__name__}",
        }

    checks = [item for item in parsed if isinstance(item, dict)]
    if not checks or res.returncode == 8 or any(_is_pending(check) for check in checks):
        return {
            "status": "ok",
            "notify": False,
            "stop": False,
            "data": {"pr": pr_ref, "repo": repo, "checks": checks},
        }

    failed = [c for c in checks if str(c.get("bucket") or "").lower() in {"fail", "cancel"}]
    passed = [c for c in checks if str(c.get("bucket") or "").lower() == "pass"]
    skipped = [c for c in checks if str(c.get("bucket") or "").lower() == "skipping"]

    outcome_label = "failed" if failed else "passed"
    pr_label = f"PR {pr_ref}" if pr_ref else "current branch PR"
    if repo:
        pr_label = f"{repo} {pr_label}"

    lines = [
        f"GitHub checks finished for {pr_label}: "
        f"{len(passed)} passed, {len(failed)} failed, {len(skipped)} skipped."
    ]
    for check in failed or checks:
        name = str(check.get("name") or "unnamed-check")
        state = str(check.get("state") or check.get("bucket") or "unknown")
        link = str(check.get("link") or "").strip()
        lines.append(f"- {name}: {state}" + (f" ({link})" if link else ""))

    return {
        "status": "ok",
        "notify": True,
        "stop": True,
        "objective": f"PR checks {outcome_label}: {pr_label}",
        "message": "\n".join(lines),
        "data": {
            "pr": pr_ref,
            "repo": repo,
            "outcome": outcome_label,
            "counts": {
                "total": len(checks),
                "pass": len(passed),
                "fail": len(failed),
                "skipping": len(skipped),
            },
            "checks": checks,
        },
    }
