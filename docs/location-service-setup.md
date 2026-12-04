# Location service installation

The location MCP service runs on the main bundle (Oracle Linux ARM64) for CoS and the coder and researcher workers, and for the delegated Claude Code and Antigravity sessions those workers run. The release runbook must already have installed `battuta-location` and `battuta-packaging`. Influencer machines do not run it.

## Google keys

Create two keys in Google Cloud for the project that owns the Maps platform.

1. **Server key** (`GOOGLE_MAP_SERVER_API_KEY`): enable Places API (New) and Geocoding API; restrict the key to those two APIs. Set a daily quota and a budget alert.
2. **Browser key** (`GOOGLE_MAP_EMBED_API_KEY`): enable Maps JavaScript API and Places API (New); restrict the key by HTTP referrer to `<BATTUTA_ARTIFACT_BASE_URL>/*`. Pages on the artifact domain then display maps; any other site is refused.

Put both values in `.env.prod`. The names are in `.env.example`. Leave them empty only if map features are not wanted: without the server key the Google tools return `missing_server_key`, and without the browser key maps show a Google error on the page.

## Checks after approved activation

After the owner approves service activation, check the service and the bots that use it. Run these as written; stop and report any failure without restarting services or invoking any model:

```sh
curl -fsS http://127.0.0.1:8904/health
grep -q '"battuta-location"' ~/.battuta/pi-bots/cos-bot/.pi/mcp.json
```

`/health` answers `{"status":"ok"}` with HTTP 200. For each configured coder or researcher worker (replace `worker-1` with the configured instance):

```sh
test -s ~/.battuta/pi-bots/worker-1/.pi/harness-mcp.json
claude mcp get battuta-location
```

`claude mcp get battuta-location` must list `http://127.0.0.1:8904/mcp`. The worker's `harness-mcp.json` must name `battuta-location`.

Live product checks (a real place search, a map page on the artifact domain) are the owner's to run; setup does not make Google requests.

See [location service operations](location-service.md) for tools, storage, quotas and error codes.
