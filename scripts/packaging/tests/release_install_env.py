"""Release-install helpers shared by the opt-in integration run; stdlib only."""

import shutil


def tool_environment(env, work, name):
    return {
        **env,
        "UV_TOOL_DIR": str(work / "tools" / name),
        "UV_TOOL_BIN_DIR": str(work / "bin" / name),
    }


def remove_installs(work):
    """Delete the uv tool, shim, runtime, cache and data trees an install test created under tmp_path.

    The home, cache and data directories are the test's own HOME and XDG/uv directories under tmp_path, never a shared
    cache; stubs, logs and config files stay.
    """
    for name in ("tools", "bin", "battuta", "cache", "data", "home"):
        shutil.rmtree(work / name, ignore_errors=True)
