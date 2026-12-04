# Document service installation

The document MCP service runs on the main bundle (Oracle Linux ARM64) for CoS, Manager, the coder and
researcher workers, and the Claude Code and Antigravity sessions those workers delegate to.
The release runbook must already have installed `battuta-doc` and `battuta-packaging`.
Have the owner provide Claude Code so `claude` is on `PATH` before worker
configuration registers the service there and fails if `claude` is missing.

Models download on the service's first start into `~/.battuta/doc-service/models`. To have
them in place beforehand, run this once; it is idempotent:

```sh
battuta-doc install-models
```

Release unit generation and approved activation belong to the release runbook.
Keep `~/.battuta/doc-service/`
when replacing a release; it holds the models and converted results.

## Pre-start configuration checks

After configuring the main bundle, check CoS and Manager. If coder/researcher
workers are selected, also check Claude registration and each worker's file
(replace `worker-1` with the configured instance). Skip worker-only commands
when no such worker is configured:

```sh
grep -q '"battuta-doc"' ~/.battuta/pi-bots/cos-bot/.pi/mcp.json
grep -q '"battuta-doc"' ~/.battuta/pi-bots/manager-bot/.pi/mcp.json
claude mcp get battuta-doc
test -s ~/.battuta/pi-bots/worker-1/.pi/harness-mcp.json
```

`claude mcp get battuta-doc` must list `http://127.0.0.1:8903/mcp` with a timeout of
`1020000ms`. The worker's `harness-mcp.json` must exist (it is written for researcher and coder
workers). CoS's and Manager's `mcp.json` must name `battuta-doc`. Every command
must exit zero; stop and report a failure without starting bots or invoking models.

## Health check after approved activation

```sh
curl -fsS http://127.0.0.1:8903/health
test -s ~/.battuta/doc-service/state.json
```

`/health` answers with HTTP 503 and `"state":"warming_up"` while models download,
then `{"ready":true,...}`. `state.json` appears once the first model group is
installed; its absence before that is not a pre-start failure. Both checks must
succeed before readiness is accepted. Stop and report warming or failure rather
than automatically retrying, restarting, or repairing the service.

See [document service operations](doc-service.md) for tools, limits and privacy.
