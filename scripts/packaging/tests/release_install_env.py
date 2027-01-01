"""Release-install helpers shared by the opt-in integration run; stdlib only."""

import shutil


def tool_environment(env, work, name):
    return {
        **env,
        "UV_TOOL_DIR": str(work / "tools" / name),
        "UV_TOOL_BIN_DIR": str(work / "bin" / name),
    }


def remove_installs(work):
    """Delete the uv tool, shim, cache and data trees under work, plus node_modules and the npm cache under work/home
    and work/battuta; config, logs and other files under home and battuta stay.
    """
    for name in ("tools", "bin", "cache", "data"):
        shutil.rmtree(work / name, ignore_errors=True)
    shutil.rmtree(work / "home" / ".npm" / "_cacache", ignore_errors=True)
    node_modules = [
        path
        for root in (work / "home", work / "battuta")
        for path in root.rglob("node_modules")
        if path.is_dir()
    ]
    for path in node_modules:
        shutil.rmtree(path, ignore_errors=True)
