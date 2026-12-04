# Artifact service

The service exposes published artifacts and explicitly allowlisted host files at `/artifacts/`. HTML presentations and rendered Markdown use stable `/artifacts/a/<slug>/` URLs. New artifacts generate a minimal vendor-selected HTML bundle in the owning project as a draft; existing Markdown is published in place. Serving and withdrawal never copy, move or delete originals.

## Runtime boundaries

- FastAPI/Uvicorn binds only to `127.0.0.1:8000` by default. The existing tunnel must forward `/artifacts/...` unchanged.
- The local Click CLI owns SQLite writes; HTTP exposes no management API. An exact file allowlist is checked on every artifact request.
- Alembic creates/upgrades the schema only during explicit setup. Startup checks its revision and fails with setup guidance if missing or incompatible.
- The registry has `artifacts` and `artifact_files` tables, plus Alembic's revision table. Status is constrained to `draft`/`published`, with a draft database default. Updates, publication and file-list replacement are transactional; optional expected revisions detect conflicting changes.
- A persistent read-only aiosqlite connection checks SQLite `data_version` every second. SSE refresh hints update open indexes; a five-second browser fetch also covers silently buffered streams. Every catalog request queries SQLite, so no event delivery is required for correctness.

The default registry is `~/.battuta/artifacts/registry.sqlite3`. `BATTUTA_ARTIFACT_DB` overrides it for setup, CLI, and service; all must use the same value. `BATTUTA_ARTIFACT_BASE_URL` supplies published URLs and is validated before publication; set it in `.env.prod` from the `.env.example` entry and load it for direct CLI use. Initialization and draft inspection do not need it. It does not rewrite HTTP routes: preserve the `/artifacts` prefix.

## Service operation

The release user unit restarts on failure and mounts the filesystem read-only
within its namespace. It runs installed `battuta-packaging run-component`, which
loads the private environment and executes `battuta-artifact serve`. User-service
sandbox support depends on host namespaces; inspect errors rather than silently
disabling protection. Ask the operator to enable lingering if needed.
Use `systemctl --user status battuta-artifacts.service` and
`journalctl --user -u battuta-artifacts.service -n 50` for diagnostics.

## Project-owned initialization and publication

`init` requires an explicit registered project and never reads or changes selection. It reuses `ProjectRegistry.load(name)` directly without Linear credentials. The destination is `<managed-project-root>/artifacts/<artifact-name>/`, beside `code/`. Existing destinations are never merged or overwritten. Descriptor-relative exclusive directory/file creation rejects symlink ancestors and races between initializers. On an in-process failure, roll back the draft and remove only the newly created incomplete bundle; a directory left after process death is preserved and blocks retry until the operator inspects it.

The packaged starter owns `file-meta.json`: exact source inventory, purposes and initial sharing flags. Validate safe unique paths, types, regular sources and inventory completeness before output. Add only the resolved extension CSS and composed dependency notices. Escape title/description in HTML and serialize the inline import map script-safely. The descriptor stays private in the package. `init` returns the absolute directory, draft, annotated tree, guidance and capability summaries (purpose, public import names, local stylesheets, selected/required status).

`init` requires at least one explicit repeatable `--vendor`. The offline catalog owns pinned CDN ESM mappings, upstream CSS URLs, local style sources, dependency relationships and provenance/license resources. Selecting live-diagram includes Mermaid once in canonical order. JS remains inert until imported. Each resolved capability generates `vendor/<name>.css`, linked after the copied `theme.css` and base `styles.css`, with pinned upstream CSS imports where required and scoped maintained host rules. CSS/fonts load eagerly; no JS is downloaded by initialization. Reveal uses base CSS plus a scoped local treatment, not a global stock theme; use embedded mode when crafting a deck.

Base output is `index.html`, `theme.css`, `fonts/gabarito-latin.woff2`, `styles.css`, `index.js`, `vendor/importmap.json`, and composed `NOTICE.txt` (including the Gabarito font licence), plus resolved extension styles. `theme.css` and the font are copies of the server's packaged theme, so later redesigns never restyle existing bundles; `init` also writes the project's paint colour (see [Visual theme](#visual-theme)) onto `<body>`. HTML/base JS/CSS, theme, font and extension CSS form the initial exact runtime allowlist; map/notices stay private. No usage guide is generated. Usage and activation examples live in the artifacts skill's owned references. Native import maps must be inline; the companion JSON is equal at generation time and must be synchronized manually after author edits. Copied CSS is editable, not an enforced runtime theme.

Drafts reserve their slug/project identity and are visible to local management, but never public HTML/JSON catalogs or direct entry/asset requests. Status is checked before opening any source; draft URLs return the same generic 404 as unknown resources. SSE events remain metadata-free refresh hints, including for draft changes.

`publish` revalidates stored runtime mappings and explicit additional files, then atomically exposes the draft and bumps its revision. An unchanged repeat is idempotent; stale expected revisions fail. Authors may replace/remove starter assets using a complete explicit `replace-files` set, retaining the managed root and `index.html` entry. Files are not recursively shared. Source edits do not change publication status and are live for published originals.

`add-file --type markdown` validates an existing absolute regular UTF-8 Markdown source and immediately creates a published single-file record pointing to it. It creates no bundle, wrapper or project and shares no adjacent files. The artifacts skill owns the single runtime command reference.

The separately published artifact wheel includes starter/catalog/style resources,
licenses, and migrations. It declares `battuta-project` as a dependency; release
installation supplies that release's project wheel explicitly to uv, rather than
embedding it inside the artifact wheel or bot archive. Provisioning invokes the
installed `battuta-artifact setup`, which applies pending Alembic migrations. Startup still
never migrates.

Installed-wheel resource acceptance runs with `uv run --project artifact-service --locked python -m pytest artifact-service/tests/integration/test_resources.py`. It uses disposable files, not bot/model calls or production state. Real browser/CDN behavior requires separate authored-artifact review; mocked/offline tests do not verify it.

## Maps on pages

`battuta-artifact add-map --project <project> --artifact <name> --map-id <map_id> [--slot main]` draws one location map from the [location service](location-service.md) into the draft's entry page. It fetches the map from the service's `/maps/{map_id}`, so the page carries the data itself, and it writes one managed block per `--slot` (repeat for one map per day). Rerunning replaces the block. If the service is down, the map has expired, or the page has no `</body>`, the command fails and the page is left byte-for-byte unchanged. The page holds only the placeholder `__BATTUTA_MAPS_KEY__`, never the key, and the command prints no key.

When the server serves an HTML file that contains the placeholder, it substitutes the value of `GOOGLE_MAP_EMBED_API_KEY` and returns the page with `Referrer-Policy: strict-origin-when-cross-origin`. A missing key still serves the page, with an empty value, so the map shows a Google error instead of the page failing. Other files, including Markdown, are served unchanged.

## Visual theme

The package's `assets/theme.css` holds the shared tokens, the self-hosted Gabarito font and the article and error styles; the server serves it at `/artifacts/theme.css` and `catalog.css` adds only the home page's tiles and deck. The font URL is relative (`fonts/gabarito-latin.woff2`), so the same file works on the server and inside a bundle.

Each project has a stable paint colour: the first eight bytes of SHA-256 over the project key's UTF-8, modulo the twelve-entry palette in `palette.py`, each paired with black or white text that keeps 4.5:1 contrast. Work without a project is black. The colour is computed only in Python and reaches the home page through the catalog JSON (`colour: {paint, ink}`), the Markdown page through its template, and new bundles at `init`. Colour collisions between projects are accepted.

## Serving behavior and security

The entry extension selects HTML or Markdown. File extensions determine MIME types without inspecting content. Markdown uses markdown-it-py with raw HTML disabled; its sources must be UTF-8. Additional allowlisted Markdown files also render as HTML.

Relative assets retain their registered directory structure. Nested entry pages redirect to their exact public path so relative links resolve correctly. Root-relative URLs such as `/app.js` need the correct build base; external CDN assets remain external browser requests.

Source files are opened using descriptor-relative, no-symlink operations on POSIX hosts. The response streams that same open file handle through Starlette; it never reopens an unchecked path. Non-regular files and unregistered paths return generic errors without local filesystem details. There are no directory listings or arbitrary directory mounts. HTTP range/conditional-response optimizations are not provided for original files in v1.

Source edits are live, and deleted/moved sources become unavailable. File changes do not modify registry timestamps or trigger catalog events. Editing multiple bundle files is not an atomic publication; manage consistency in the source build. Responses use `Cache-Control: no-store`; configure the tunnel/CDN not to override it. Deregistration blocks subsequent lookups, not in-flight streams or already downloaded content.

**Only register trusted content.** HTML/JavaScript executes under the public site's origin. Markdown rendering does not sandbox other artifact HTML. Cloudflare Access should protect private artifacts. A compromised server process can read whatever its OS identity permits: the HTTP allowlist is not an OS sandbox. The service's read-only filesystem policy prevents writes, not unrelated reads; restrict account permissions accordingly. Hard links to other files are also governed by the account's permissions, not detectable as symlink escapes.
