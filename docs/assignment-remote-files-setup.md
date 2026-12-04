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
`SUPABASE_SECRET_KEY` environment variable. For source or release configuration,
check each selected bot by passing its actual instance name below. Repeat only
for configured bots; influencer deployments need no CoS/Manager files. Do not
print credentials or contact bots:

```sh
python3 - worker-1 <<'PY'
import json
import re
import sys
from pathlib import Path
bot = sys.argv[1]
assert bot in ("cos-bot", "manager-bot") or re.fullmatch(r"worker-[1-9][0-9]*", bot)
path = Path.home() / ".battuta/pi-bots" / bot / ".pi/mcp.json"
server = json.loads(path.read_text())["mcpServers"]["assignment-files"]
assert server["url"].endswith("/functions/v1/assignment-files")
assert server["headers"] == {"apikey": "${SUPABASE_SECRET_KEY}"}
assert server["exposure"] == "hidden"
assert server["toolExposure"] == dict.fromkeys(
    ("list_assignment_files", "download_assignment_file"), "codemode"
)
assert path.stat().st_mode & 0o777 == 0o600
print("Remote file configuration checks passed")
PY
```

The success line is the expected result; stop if any check fails. Review skipped
private configuration during release setup rather than overwriting it.
Selected skills live in the source/installed profile, not necessarily in the
private agent directory. See [remote file behavior](assignment-remote-files.md)
for upload and delivery boundaries.
