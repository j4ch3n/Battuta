# Document service operations

One local server at `http://127.0.0.1:8903` (`/mcp`, `/health`) converts documents, including PDFs,
office files and plain images, into Markdown folders with Docling, and stores readable Markdown a bot
already has. Every result has a `doc_id`, so a bot can hand a document on instead of converting or
fetching it again. CoS reaches it as the `battuta-doc` MCP server. The coder and researcher delegated
harnesses reach it through Claude Code's user configuration and each worker's `harness-mcp.json`; Manager
and the workers' own Pi sessions do not declare it ([harness MCP contract](delegation.md#harness-mcp-servers)).
Conversion runs on this host and never sends document bytes to a hosted parser. Text a bot then reads
from the result reaches its own model.

## Tools

| Tool                 | Purpose                                                                                       |
| -------------------- | --------------------------------------------------------------------------------------------- |
| `doc_convert`        | Convert a file and block until done (up to 15 minutes). Repeating an identical call joins it. |
| `doc_import`         | Store Markdown plus its `origin` (URL or absolute path) as a finished document.               |
| `doc_job`            | Progress or final result for a `doc_id`. Never waits.                                         |
| `doc_page_image`     | Render one page of a converted PDF to PNG, for checking tables, OCR and charts.               |
| `doc_service_status` | Readiness, models, running and queued jobs, cache size, limits.                               |
| `doc_list`           | Converted documents kept by the service.                                                      |
| `doc_delete`         | Delete one document by `doc_id`, or every document older than N days.                         |

`doc_convert` parameters: `source` (absolute path), `pages` (such as `1-5,9`), `ocr`
(`auto`, `off`, `force`), `ocr_languages`, `tables` (`off`, `fast`, `accurate`), `figures`
(`off`, `extract`, `describe`), `charts` (default on) and `formulas` (default off). Results
and errors are JSON text; errors carry a `code`. While a call blocks, the server sends an MCP
progress notification every 15 seconds. A job still running at the wait cap returns
`status: "running"` with a `next_step` telling the caller to repeat the call.

A non-contiguous `pages` list converts the range from its first to its last page.

`doc_import` takes `markdown`, `origin` and an optional `title`. Its `doc_id` hashes the origin and
the Markdown, so an identical import returns the existing result. Its folder holds `document.md`
unchanged, a short `INDEX.md` with the origin and size, and `status.json`. CoS's `source_keep` tool
fetches a web page through pi-web-access and imports it this way.

## Result folder

`~/.battuta/doc-service/docs/<doc_id>/`, where `doc_id` hashes the file bytes, suffix, options
and Docling version, so the same file with the same options is converted once.

| Path                           | Content                                                                        |
| ------------------------------ | ------------------------------------------------------------------------------ |
| `INDEX.md`                     | Map: files, outline, tables, figures, page-to-line table. Written last.        |
| `document.md`, `document.json` | Markdown (figures marked `<!-- fig-NNN -->`) and the lossless Docling document |
| `tables/tbl-NNN.csv`           | One CSV per table                                                              |
| `figures/fig-NNN.png`, `.csv`  | Figure images and extracted chart data                                         |
| `source.pdf`, `pages/pNNN.png` | Copy of a PDF input, and page renders made on demand                           |
| `status.json`                  | Job state, options, timings, warnings                                          |

## Limits and safety

| Limit               | Variable                          | Default                                                     |
| ------------------- | --------------------------------- | ----------------------------------------------------------- |
| Input size          | `BATTUTA_DOC_MAX_BYTES`           | 104857600                                                   |
| Pages per document  | `BATTUTA_DOC_MAX_PAGES`           | 500                                                         |
| Blocking wait       | `BATTUTA_DOC_MAX_WAIT_SECONDS`    | 900                                                         |
| Job timeout         | `BATTUTA_DOC_JOB_TIMEOUT_SECONDS` | 3600                                                        |
| Queued jobs         | `BATTUTA_DOC_MAX_QUEUE`           | 4                                                           |
| Retention           | `BATTUTA_DOC_RETENTION_DAYS`      | 14                                                          |
| Allowed input roots | `BATTUTA_DOC_INPUT_ROOTS`         | `~/.battuta/projects` and CoS's Telegram attachments folder |

One conversion runs at a time. Sources must be absolute local paths under an input root after
symlinks are resolved; URLs are rejected. A restart marks any job left running as
`failed` with code `service_restarted`; repeating the call reruns it. Results are private to the
service user and swept after the retention period.

## Models and privacy

Models download on first start into `~/.battuta/doc-service/models`, and `/health` reports
`warming_up` until they are present. Tool calls during that time return `warming_up` with
`retry_after_seconds`. Afterwards the service sets `HF_HUB_OFFLINE=1`, so conversions use no
network; the optional picture-description model is the only later download, on first use of
`figures="describe"`. Hugging Face telemetry is always disabled.

`/health` returns HTTP 503 with `state: "warming_up"` during download.
`state.json` appears after the first model group is installed. A download
failure reports `state: "failed"` with its error; a subsequent service start
retries the download. A restart is an operator recovery decision, not a setup
validation action.

## Recovery

| Code                                 | Meaning and action                                      |
| ------------------------------------ | ------------------------------------------------------- |
| `warming_up`, `busy`                 | Retry after the stated delay                            |
| `too_large`, `too_many_pages`        | Convert a page range or split the file                  |
| `encrypted`, `unreadable`            | Needs an unlocked or undamaged copy                     |
| `path_not_allowed`, `invalid_source` | Move the file under an input root, use an absolute path |
| `job_timeout`, `conversion_failed`   | Retry with `charts=false` or a smaller `pages` range    |
