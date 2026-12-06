# NotebookLM MCP setup

Applies to the main machine only. The service runs the pinned upstream
`notebooklm-py` MCP server on `127.0.0.1:8999`, shared by CoS and the researcher's
delegated harness runs. The influencer bundle does not use it.

Login happens on a development machine, because it opens a browser. The host runs the
server headless and uses the copied login file.

## Versions

- Pinned upstream: `notebooklm-py==0.8.7` (MIT). The source checkout pins it in
  `scripts/notebooklm/pyproject.toml`; the host installs the same version.
- Upgrade: change the pin in `scripts/notebooklm/pyproject.toml`, run `uv lock`, verify the
  login check and the service on the development machine, then update the host tool and restart
  the service after owner approval.

## Development machine: create the login file

1. Install the browser extra and log in once with a display:

   ```sh
   uv tool install --managed-python --python 3.12 "notebooklm-py[browser]==0.8.7"
   notebooklm login --master-token --account <email>
   ```

2. Confirm the file exists in the default profile: `~/.notebooklm/profiles/default/master_token.json`.

The master token is a durable, full-account credential. Use the owner's dedicated account, keep it
out of the repository, releases and bot profiles, and revoke it if it leaks.

## Host: install and place the login file

1. Install the pinned server, with its MCP and headless extras:

   ```sh
   uv tool install --managed-python --python 3.12 --no-build "notebooklm-py[mcp,headless]==0.8.7"
   ```

2. Copy `master_token.json` from the development machine to the host's default profile, then restrict it:

   ```sh
   install -d -m 0700 ~/.notebooklm/profiles/default
   scp <dev-host>:.notebooklm/profiles/default/master_token.json ~/.notebooklm/profiles/default/
   chmod 0600 ~/.notebooklm/profiles/default/master_token.json
   ```

   Do not copy it anywhere else. The running server refreshes cookies from this file while it runs.

## Checks before activation

Run after `battuta-packaging install-services` and before the owner activates the services. Stop
the NotebookLM service first if it is already running, because the port check needs the port free.

```sh
battuta-packaging notebooklm-check
```

It fails if `127.0.0.1:8999` is in use, or if the login check reports a failure. It names the failed
checks only. On failure, stop and report it; do not log in or repair from the host.

## After owner activation

`battuta-notebooklm.service` is listed in the activation command printed by `install-services`.
After activation, confirm that the MCP endpoint answers. This sends only an MCP `initialize`
request and makes no model call:

```sh
curl -fsS -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8999/mcp \
  -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"health","version":"0"}}}'
```

Expected output: `200`.

## Owner-only

- Do not print, log, or commit the login file.
- Do not expose port 8999 beyond loopback.
- Live NotebookLM calls and bot behavior are the owner's acceptance checks, not setup checks.
