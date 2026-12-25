# Artifact service

The service exposes published artifacts and explicitly allowlisted host files at `/artifacts/`. HTML presentations and rendered Markdown use stable `/artifacts/a/<slug>/` URLs. New artifacts generate a minimal vendor-selected HTML bundle in the owning project as a draft; existing Markdown is published in place. Serving and withdrawal never copy, move or delete originals.

## Runtime boundaries

- FastAPI/Uvicorn binds only to `127.0.0.1:8000` by default. The existing tunnel must forward `/artifacts/...` unchanged.
- The local Click CLI owns SQLite writes; HTTP exposes no management API. An exact file allowlist is checked on every artifact request.
- Alembic creates/upgrades the schema only during explicit setup. Startup checks its revision and fails with setup guidance if missing or incompatible.
- The registry has `artifacts` and `artifact_files` tables, plus Alembic's revision table. Status is constrained to `draft`/`published`, with a draft database default. Updates, publication and file-list replacement are transactional; optional expected revisions detect conflicting changes.
- A persistent read-only aiosqlite connection checks SQLite `data_version` every second. SSE refresh hints update open indexes; a five-second browser fetch also covers silently buffered streams. Every catalog request queries SQLite, so no event delivery is required for correctness.

The default registry is `~/.battuta/artifacts/registry.sqlite3`. `BATTUTA_ARTIFACT_DB` overrides it for setup, CLI, and service; all must use the same value. `BATTUTA_PRIVATE_ARTIFACT_BASE_URL` supplies published URLs and is validated before publication; set it in `.env.prod` from the `.env.example` entry and load it for direct CLI use. Initialization and draft inspection do not need it. It does not rewrite HTTP routes: preserve the `/artifacts` prefix.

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

`init` requires at least one explicit repeatable `--vendor`. The offline catalog owns pinned CDN ESM mappings, upstream CSS URLs, local style sources, dependency relationships and provenance/license resources. Selecting live-diagram includes Mermaid once in canonical order. JS remains inert until imported. Each resolved capability generates `vendor/<name>.css`, linked after the copied `theme.css` and base `styles.css`, with pinned upstream CSS imports where required and scoped maintained host rules. CSS/fonts load eagerly; no JS is downloaded by initialization.

Base output is `index.html`, `theme.css`, `fonts.js`, `styles.css`, `index.js`, `vendor/importmap.json`, and composed `NOTICE.txt`, plus resolved extension styles. `theme.css` is copied from the server's packaged theme, so later redesigns never restyle existing bundles; `init` also writes the project's paint colour (see [Visual theme](#visual-theme)) onto `<body>`. HTML/base JS/CSS, theme and extension CSS form the initial exact runtime allowlist; map/notices stay private. No usage guide is generated. Usage and activation examples live in the artifacts skill's owned references. Native import maps must be inline; the companion JSON is equal at generation time and must be synchronized manually after author edits. Copied CSS is editable, not an enforced runtime theme.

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

## Versions

`build` copies the working files into `versions/<slug>/N/` as draft version N. Version files are write-once and become read-only when the snapshot completes. Each file's SHA-256 is stored in its `artifact_version_files` row.

A file whose bytes match the same path in the previous version is hard-linked to that version instead of copied. Changed and new files are copied. Links join only version directories: working files are always copied, so an in-place edit never changes a version. If `os.link` fails, the bytes are copied. Deleting a version removes only its own entries; other versions keep shared bytes. Versions built before the hash column existed are not re-read or relinked.

## Apps

`kind` is `static` (default) or `app`, set at `init`. An app is a TanStack Start app in SPA mode, with React, Tailwind v4, `@cloudflare/vite-plugin` and the `cf` CLI. Its code runs as one Worker, `battuta-app-<slug>`, for both visibilities. The front end is built static files; server functions run in the Worker.

- **Visibility:** an app is private unless `init --subdomain` is given. A private app is routed at `<private host>/artifacts/a/<slug>/_serverFn/*`. Cloudflare Access on the private host authenticates every request at the edge before the route runs; the Worker does not check identity, so Access must cover that path with no bypass. A public app is served on its custom domain `<subdomain>.<public domain>` by its own Worker. It is not part of the shared public Worker. `workers.dev` and preview URLs are disabled for both.
- **Base path:** `BATTUTA_BASE_PATH` is `/artifacts/a/<slug>/` for a private app and `/` for a public app. The CLI sets it for preview and build.
- **Working folder:** the author edits `package.json` (the entry), `cloudflare.config.ts`, `src/`, `public/` and `test/`. battuta-artifact owns the rest of the fixed paths below. Hidden paths and `node_modules`, `dist` and `.cloudflare` are never stored in versions.

| Path                                     | Owner          | Purpose                                                                                |
| ---------------------------------------- | -------------- | -------------------------------------------------------------------------------------- |
| `package.json`                           | author         | The app's entry (`entry_path`).                                                        |
| `cloudflare.config.ts`                   | author         | Compatibility date, flags, entrypoint, the author's own bindings and variables.        |
| `vite.config.ts`                         | starter        | Reads the three `BATTUTA_*` variables; keep that wiring.                               |
| `src/`, `public/`, `test/`               | author         | App code, static files, tests.                                                         |
| `src/theme.css`                          | battuta (init) | Copy of the shared theme.                                                              |
| `public/fonts.js`                        | battuta (init) | Copy of the shared font loader.                                                        |
| `src/project.css`                        | battuta (init) | Project colour (`--paint`, `--ink`).                                                   |
| `src/vendor/<name>.css`                  | battuta (init) | Catalog vendor styles, imported by `styles.css`.                                       |
| `public/licenses/`                       | battuta (init) | Licence notices of catalog vendors.                                                    |
| `src/gateways/<name>.d.ts`               | battuta (init) | Gateway contract types, one per bound gateway.                                         |
| `migrations/`                            | author         | D1 migrations, applied in name order (`--database` only; starts with `0001_init.sql`). |
| `src/server/db.ts`, `src/database.d.ts`  | battuta (init) | `db()` returns the app's D1 database; the `DB` binding type (`--database` only).       |
| `.battuta/cloudflare.json`               | battuta        | Generated config merged by `vite.config.ts`; rewritten for each preview/build.         |
| `.battuta/auxiliary.json`                | battuta        | Preview-only auxiliary Worker list (gateway fakes).                                    |
| `_build/`                                | reserved       | Must not exist in source; build refuses it.                                            |
| `node_modules/`, `dist/`, `.cloudflare/` | tooling        | Never stored in versions.                                                              |

- **Version folder:** `<registry>/versions/<artifact-id>/<N>/` mirrors the working folder's files at their own paths, plus `_build/`:

| Path             | Stored as                         | Contents                                                                                            |
| ---------------- | --------------------------------- | --------------------------------------------------------------------------------------------------- |
| `<source paths>` | served = 0                        | The working folder's files at their own paths (so `package.json` is at the root), minus exclusions. |
| `_build/site/`   | served = 1 (private) / 0 (public) | Built static files: `_build/site/index.html` (the SPA shell) and `_build/site/assets/…`.            |
| `_build/output/` | served = 0                        | Cloudflare build output (`v1/config.json`, `v1/workers/default/…`); what publish deploys.           |

- `entry_path` of every app version is `package.json`. The starter writes the SPA shell as `index.html`, so the shell is always `_build/site/index.html`. The shell must stay route-neutral: every route is `ssr: false`.
- **Generated config:** each preview and build writes `.battuta/cloudflare.json`. `vite.config.ts` merges it through the plugin's `config` hook, so CLI values win: `name`, routes or domains, `workersDev: false`, `previewUrls: false` and gateway bindings with `props.appId = <slug>`. The `auth` binding also names its `AuthGateway` entrypoint and props `role: "app"`, `origin` (the app's `https://<subdomain>.<public domain>`) and `providers: ["google", "email-code"]`; preview omits `origin`. Build verifies the resolved `worker.config.json` in the output and fails if it differs from the expected values.
- **Build:** runs in a temporary copy of the working folder. It refuses a top-level `_build/`, writes the deploy config, runs `pnpm install --frozen-lockfile`, typecheck, tests and `vite build`, verifies `worker.config.json`, warns above the size budget, runs `cf deploy --prebuilt --dry-run` with no credentials, then writes the snapshot (source, `_build/site/`, `_build/output/`) in one step. Unchanged files hard-link to the previous version. Any failure discards the build.
- **Analytics:** a public app's build adds the Cloudflare Web Analytics beacon, with `BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN`, before `</body>` of every built HTML page, so the deployed Worker and `_build/site/` both carry it. The build fails if the token is unset or a page has no closing `</body>`. Private apps get no beacon. Static public pages use the same token; the hostname tells artifacts apart. An app made public earlier reports only after it is rebuilt and published.
- **Publish:** copies the version's `_build/output/` to `<temp>/.cloudflare/output/` and runs `cf deploy --prebuilt --tag v<N> --message …` in `<temp>`. Nothing is rebuilt. A failed deploy returns `DEPLOY_FAILED` (exit `7`) and version N stays a draft. Public apps refuse `--private` and subdomain changes; private apps refuse `--public`.
- **Rollback to M:** the Python SDK lists the Worker's versions, selects the one whose `annotations["workers/tag"]` is `v<M>`, and calls `deployments.create(strategy="percentage", versions=[{version_id, percentage: 100}])`. Then M's `_build/site/` is served. If the tag cannot be activated, rollback returns `DEPLOY_FAILED` and changes nothing.
- **Database:** `init --database` (apps only; `--database` on a static page is refused) adds `migrations/0001_init.sql`, a commented example, and `src/server/db.ts`, and records `has_database` on the artifact. Migrations are stored in every version like other source files. Publish finds the Cloudflare D1 database named `battuta-app-<slug>` (exact name; otherwise it creates one) and records its ID on the artifact. Then it runs `cf d1 migrations apply <id> --dir migrations` on the version's `migrations/` before `cf deploy`. A failed database step or migration returns `DEPLOY_FAILED` (exit `7`) and the version stays a draft. The Worker's `DB` binding is written into the built config at deploy, because the build runs before the ID is known. Migrations only add: rollback switches code, not schema, so write each change as a new migration file. In preview, the starter applies the migrations to a local D1 itself on first use, with no cloud access.
- **Teardown:** `deregister` and `deregister-project` delete the Worker's route in the private zone (private) or its custom domain (public), then the Worker, then the record. A failure returns `CLOUD_CLEANUP_FAILED` (exit `8`) and removes nothing. `battuta-project remove` stops and keeps the project in that case. An app's D1 database is kept by default, and the output lists it as `databases_kept` with its `name` and `id`. `--delete-data` deletes the database after the Worker; a database already gone is not an error. A later app with the same slug and `--database` adopts a kept database by name.
- **Preview:** `vite dev` runs on a free 9xxx port with the dev config. Gateways are fakes as auxiliary Workers with `appId = <slug>-dev`. Credentials are stripped, the process has its own process group, and it stops after a fixed 30-minute lifetime. It does not build. `preview --json` returns a `log` path: vite's stdout and stderr are kept in `.battuta/preview/vite.log` in the app folder, so a startup failure such as a gateway binding error can be read there. Each start overwrites that file.
- **Local serving (private):** `/artifacts/a/<slug>/<path>` serves `_build/site/<path>`. `/` and extensionless paths with no matching file serve `_build/site/index.html` (SPA fallback). A public app has no local serving.
- **Size:** the static output has a soft budget of 20 MB. Build warns above it and never fails.
- **Gateways:** shared gateway Workers are separate deployments reached by service binding, and are deployed before any app that binds them. `--gateway` copies the gateway's types into `src/gateways/`; the catalog is packaged in `authoring/gateways.json`.
- **Auth gateway:** `--gateway auth` is public-only. `init` and `publish` refuse it for a private app. Only this gateway adds starter files: the `/api/auth/*` server route, `src/server/auth.ts` (`currentUser()`), and `src/components/SignInScreen.tsx` with its `SignIn.tsx` (the Google button and the email-code form). Preview uses a fake that signs in one fixed user, sends no code mail, and never touches `AUTH_DB`. Users are activated by the owner in the gateway's database, not by this CLI.
- **Packages:** `vendors.json` entries carry the npm package name at the catalog version. Apps get exact npm dependencies and the vendor CSS. Static pages keep CDN import maps.
- **Exit codes:** `0` success, `2` invalid input, `3` missing artifact, `4` conflict, `5` storage, access or schema failure, `6` public sync failure, `7` backend deploy failure (`DEPLOY_FAILED`), `8` cloud cleanup failure (`CLOUD_CLEANUP_FAILED`).

## Preview

`battuta-artifact preview` starts a separate process that serves the artifact's working folder on `127.0.0.1` (a free port unless `--port` is given) and returns its URL and PID at once. It serves only the files in the current file list; other paths return a 404 that names the missing file and the `build --file` fix. Served HTML carries a small script that polls `/__preview/state` once a second and reloads the tab when a listed file's size or modification time changes, a listed file disappears, or the file list changes. Polls do not count as activity. The process exits after 30 idle minutes. Only requests whose `Host` is the preview's own `127.0.0.1:<port>` or `localhost:<port>` are served; any other `Host` gets 403, so another site resolving to loopback cannot read the folder. Preview writes nothing to the registry and is not a version. App preview is described under Apps.

## Public publishing

`publish --public`, `publish --private` and `sync-public` update one Cloudflare Worker, `battuta-public-artifacts`, which serves static pages only. Apps have their own Worker; see Apps. Private operations never read Cloudflare credentials or touch the network. Public operations need `BATTUTA_PUBLIC_ARTIFACT_BASE_URL`, `BATTUTA_PUBLIC_ARTIFACT_RUM_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` (see [artifact service setup](artifact-service-setup.md)).

- **Layout:** every public change rebuilds the whole Worker from the registry. `--subdomain` is required for `--public` unless the artifact already keeps one. Each public artifact's files are uploaded as assets under its subdomain: `<subdomain>/…`. HTML copies get the measurement beacon before `</body>` at deploy time; registry snapshots are unchanged. The workers.dev route is disabled on every deploy.
- **Routing:** the Worker answers only `<label>.<domain>` hosts whose label is a single DNS label, and rejects encoded path separators (`%2f`, `%5c`). It maps a request to `/<label><path>`, so one label cannot reach another's files. Redirects that point inside the label have the internal prefix removed.
- **Sync:** each sync runs under `public-sync.lock` beside the registry, so concurrent publishes serialize. It refuses a subdomain whose DNS record this Worker does not own, never overwrites an existing DNS record, and detaches only custom domains attached to this Worker. With no public artifacts, every such domain is detached and the Worker is deleted with its files; the next public publish creates it again.
- **Failures:** a Cloudflare or filesystem error raises `PUBLIC_SYNC_FAILED` (exit `6`). The message names the step that failed (for example asset upload or domain attach) and the SDK error type, with credentials redacted. The registry change made before the sync stays recorded; fix the cause and run `sync-public`, which re-deploys the whole public set. A failure can leave domain changes partly applied, so re-running `sync-public` is the recovery.
- **Limits:** each file at most 25 MiB and at most 20,000 files per Worker version. Public HTML must have a closing `</body>`; Markdown artifacts cannot be public.

## Maps on pages

`battuta-artifact add-map --project <project> --artifact <name> --map-id <map_id> [--slot main]` draws one location map from the [location service](location-service.md) into the draft's entry page. It fetches the map from the service's `/maps/{map_id}`, so the page carries the data itself, and it writes one managed block per `--slot` (repeat for one map per day). Rerunning replaces the block. If the service is down, the map has expired, or the page has no `</body>`, the command fails and the page is left byte-for-byte unchanged. The map is drawn with Leaflet on OpenStreetMap tiles. The page must select the `leaflet` vendor at `init` (`--vendor leaflet`), or the command refuses it, because the library comes from the page's import map. The server serves HTML files unchanged.

## Visual theme

The package's `assets/theme.css` holds shared tokens and article and error styles; the server serves it at `/artifacts/theme.css` and `catalog.css` adds the home page's tiles and deck. New bundles load Gabarito, Noto Sans SC and Noto Sans TC from Google Fonts, with fonts.loli.net as the fallback and system fonts if neither loads. Existing bundles retain their own copied theme and assets.

Each project has a stable paint colour: the first eight bytes of SHA-256 over the project key's UTF-8, modulo the twelve-entry palette in `palette.py`, each paired with black or white text that keeps 4.5:1 contrast. Work without a project is black. The colour is computed only in Python and reaches the home page through the catalog JSON (`colour: {paint, ink}`), the Markdown page through its template, and new bundles at `init`. Colour collisions between projects are accepted.

## Serving behavior and security

The entry extension selects HTML or Markdown. File extensions determine MIME types without inspecting content. Markdown uses markdown-it-py with raw HTML disabled; its sources must be UTF-8. Additional allowlisted Markdown files also render as HTML.

Relative assets retain their registered directory structure. Nested entry pages redirect to their exact public path so relative links resolve correctly. Root-relative URLs such as `/app.js` need the correct build base; external CDN assets remain external browser requests.

Source files are opened using descriptor-relative, no-symlink operations on POSIX hosts. The response streams that same open file handle through Starlette; it never reopens an unchecked path. Non-regular files and unregistered paths return generic errors without local filesystem details. There are no directory listings or arbitrary directory mounts. HTTP range/conditional-response optimizations are not provided for original files in v1.

Source edits are live, and deleted/moved sources become unavailable. File changes do not modify registry timestamps or trigger catalog events. Editing multiple bundle files is not an atomic publication; manage consistency in the source build. Responses use `Cache-Control: no-store`; configure the tunnel/CDN not to override it. Deregistration blocks subsequent lookups, not in-flight streams or already downloaded content.

**Only register trusted content.** HTML/JavaScript executes under the public site's origin. Markdown rendering does not sandbox other artifact HTML. Cloudflare Access should protect private artifacts. A compromised server process can read whatever its OS identity permits: the HTTP allowlist is not an OS sandbox. The service's read-only filesystem policy prevents writes, not unrelated reads; restrict account permissions accordingly. Hard links to other files are also governed by the account's permissions, not detectable as symlink escapes.
