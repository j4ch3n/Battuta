# Memory service installation

For the main bundle, use the same login user and HOME for setup, the server, and the bots. The server
itself needs no LLM credential. The nightly dream uses the configured local
model runner as that user, so it must be installed and signed in. CoS pre-reply
recall selection uses CoS's current Pi model and its provider authentication;
it does not require a separate model runner.

## OCI ARM64 baseline

The release target is Oracle Linux 9 on OCI Ampere A1: `uname -m` must report
`aarch64`, `getconf LONG_BIT` must report `64`, and glibc must be at least 2.28.
Use the existing uv installation for managed CPython 3.12, without changing system
Python. Oracle Linux native dependencies include `libgomp` and `libstdc++`.
There is no armv7, PyTorch, GPU, or on-device compilation path.

## Provision

Source checkout:

```sh
bash scripts/setup-memory.sh
```

For a release, the release runbook must already have installed `battuta-memory`.
Load the same private environment used by services, then provision and check:

```sh
battuta-memory model install
battuta-memory model verify --json
battuta-memory doctor --json
```

Model setup provisions two pinned models from Hugging Face at fixed revisions and
verifies each file's SHA256:

- the Qwen3-Embedding-0.6B int8 ONNX embedder (about 614 MB), installed under
  `~/.cache/battuta/models/qwen3-embedding-0.6b-int8/`;
- the Qwen3-Reranker-0.6B int8 ONNX reranker (about 1.2 GB), installed under
  `~/.cache/battuta/models/qwen3-reranker-0.6b-int8/`.

The cache follows HOME, not the data directory. A verified cache is reused offline;
the server never downloads at runtime. If the reranker is missing, the service
still starts and search ranks by retrieval similarity (`reranked: false`). To
install without network access, copy `onnx/model_int8.onnx` and `tokenizer.json`
from the embedder repository into one directory and pass it as `--from-dir`, then
copy `onnx/model_quantized.onnx` and `tokenizer.json` from
`onnx-community/Qwen3-Reranker-0.6B-ONNX` into another and pass it as
`--reranker-from-dir`. The source setup script accepts the same options
(`bash scripts/setup-memory.sh --from-dir DIR --reranker-from-dir DIR`).

The two checks above must exit zero; `doctor` must print `"ready": true` with
the store path and memory count. Also check the dream/catalog prerequisites:

```sh
battuta-memory model verify --json
battuta-memory doctor --json
command -v battuta-project
```

Each must exit zero. The project catalog needs `LINEAR_API_TOKEN` in the
environment even for local listing. Stop and report any failed check. For a source checkout, use
`memory-service/.venv/bin/battuta-memory`; do not mix source and release
environments.

Keep `~/.battuta/memory/` (or the configured data directory) and the model cache
when replacing a release. Only one server may own the data directory; remote
binding is unsupported. Release unit generation and approved activation belong
to the release runbook. See [memory operations](memory-service.md) for bot
exposure, endpoint settings, and diagnostics.

## Bot exposure

- **CoS** loads the memory client extension: owner card, pre-reply recall, the
  `memory_search` and `memory_types` tools, and `memory_dream`. Its MCP
  configuration disables the memory server, so the model cannot call write or
  dream tools directly.
- **Manager** selects the `project-memory` skill and connects to the read-only
  endpoint `<BATTUTA_MEMORY_URL>/read`.
- **Workers** get no memory connection; context arrives through assignments.

CoS and the service read the project catalog with `battuta-project list --json`,
which needs the CLI on `PATH` and `LINEAR_API_TOKEN` in the environment (listing
does not contact Linear).

## Nightly dream setup

Bot configuration (source `configure` or release `configure-release --deployment main`)
reconciles the system-owned `battuta-memory-dream` job (`nightly-memory-dream` drill)
at **05:30** local time in [Herald](herald-service.md). The job asks CoS to call
`memory_dream`.

1. Stop CoS and Herald before configuration, and use the same environment as
   Herald, including any `HERALD_DB_PATH` override.
2. Run normal source configuration (`battuta-bot-setup configure`), or
   `configure-release --deployment main` for a release, which runs
   `battuta-herald reconcile-system-jobs`. It preserves existing jobs and the
   dream job's paused state; conflicting records fail without modifying the DB.
3. Check without starting CoS or Herald:

   ```sh
   test -s "${HERALD_DB_PATH:-$HOME/.battuta/herald/herald.db}"
   battuta-herald reconcile-system-jobs
   ```

   Both must exit zero; otherwise stop and report the failure. Do not trigger a
   dream as a setup check.
