# Assignment remote files setup

The Supabase project needs the assignment migrations, the private
`assignment-files` bucket migration, and the `assignment-files` Edge Function.
Use the existing operator-approved Supabase deployment workflow. The function's
`verify_jwt = false` delegates authentication to its secret-key handler; it does
not make the service public. The gateway must provide trustworthy forwarded
host, port, and protocol headers so download links point to the public origin.

Configure worker, Manager and CoS profiles using the existing bot setup workflow.
All three read files through MCP; only workers upload. No new credential is
needed: the MCP configuration references the existing
`SUPABASE_SECRET_KEY` environment variable. Check source configuration without
printing credentials or contacting bots:

```sh
python3 - <<'PY'
import json
from pathlib import Path
profile = Path.home() / ".battuta/pi-bots/worker-1/.pi"
server = json.loads((profile / "mcp.json").read_text())["mcpServers"]["assignment-files"]
assert server["url"].endswith("/functions/v1/assignment-files")
assert server["headers"] == {"apikey": "${SUPABASE_SECRET_KEY}"}
assert server["exposure"] == "hidden"
assert set(server["toolExposure"]) == {"list_assignment_files", "download_assignment_file"}
assert (profile / "skills/access-remote-files/SKILL.md").is_file()
for bot in ("cos-bot", "manager-bot"):
    reader = json.loads((Path.home() / f".battuta/pi-bots/{bot}/.pi/mcp.json").read_text())["mcpServers"]["assignment-files"]
    assert set(reader["toolExposure"]) == {"list_assignment_files", "download_assignment_file"}
print("Remote file configuration checks passed")
PY
```

The success line is the expected result; stop if any check fails. Review skipped
private configuration during release setup rather than overwriting it.
See [remote file behavior](assignment-remote-files.md) for upload and delivery
boundaries.
