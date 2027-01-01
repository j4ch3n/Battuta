"""Release-install checks keep each wheel's tool environment separate."""

from release_install_env import remove_installs, tool_environment


def test_tool_environment_is_unique_per_release_wheel(tmp_path):
    base = {"HOME": str(tmp_path / "home")}
    project = tool_environment(base, tmp_path, "battuta-project")
    packaging = tool_environment(base, tmp_path, "battuta-packaging")

    assert base == {"HOME": str(tmp_path / "home")}
    assert project["UV_TOOL_DIR"] != packaging["UV_TOOL_DIR"]
    assert project["UV_TOOL_BIN_DIR"] != packaging["UV_TOOL_BIN_DIR"]
    assert project["UV_TOOL_DIR"] == str(tmp_path / "tools" / "battuta-project")
    assert project["UV_TOOL_BIN_DIR"] == str(tmp_path / "bin" / "battuta-project")


def test_remove_installs_clears_tool_and_runtime_trees_but_keeps_logs(tmp_path):
    for name in (
        "tools/battuta-project/lib",
        "bin/battuta-project",
        "battuta/latest/bots/cos-bot/node_modules/pkg",
        "battuta/v0.5.0/bots",
        "cache/archive-v0/abc/pkg",
        "data/uv/python/cpython-x/bin",
        "home/.npm/_cacache/x",
        "home/.battuta/herald/drills",
        "home/.cache/pnpm",
        "config/systemd/user",
        "stubs",
    ):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "home/.npm/_cacache/x/y.bin").write_bytes(b"cache")
    (tmp_path / "home/.battuta/herald/drills/d.md").write_text("drill\n")
    (tmp_path / "home/.cache/pnpm/m.json").write_text("{}\n")
    (tmp_path / "config/systemd/user/battuta.service").write_text("[Unit]\n")
    (tmp_path / "stubs/claude").write_text("#!/bin/sh\n")
    (tmp_path / ".env.prod").write_text("KEY=value\n")
    log = tmp_path / "claude-calls.log"
    log.write_text("mcp\n")

    remove_installs(tmp_path)

    assert not any((tmp_path / name).exists() for name in ("tools", "bin", "battuta", "cache", "data", "home"))
    assert (tmp_path / "config/systemd/user/battuta.service").read_text() == "[Unit]\n"
    assert (tmp_path / "stubs/claude").read_text() == "#!/bin/sh\n"
    assert (tmp_path / ".env.prod").read_text() == "KEY=value\n"
    assert log.read_text() == "mcp\n"
