# Artifact commands

Run `battuta-artifact` from any directory. Flags are the input contract; there is no JSON/manifest input. `--json` works before or after management subcommands.

## Initialize and publish

```sh
battuta-artifact init sizing --project procurement --title "VRAM sizing" \
  --description "Sizing assumptions and evidence" --vendor chartjs --slug procurement-sizing --json
```

`--signups` (app only, requires `--database`) adds `migrations/0002_sign_ups.sql`, which creates the `sign_ups` table; see [database](database.md#sign-ups-and-counts). It is accepted only at `init`: no command adds it to an app created without it, so create a new app with the flag instead. After the app exists, `battuta-project ads landing <project> <slug>` records its slug so the marketing tools can read the total; no Google Ads account is needed.

`--kind static|app` selects the artifact kind; the default is `static`. `--database` (app only) gives the app a D1 database and `migrations/`; see [database](database.md). `--storage` (app only, off by default) gives the app its own R2 file bucket and file routes; see [file storage](file-storage.md). `--vendor NAME` (repeatable) is required for `static`, with at least one, and optional for `app`. `--gateway NAME` (repeatable) and `--subdomain S` are accepted only with `app`. An app is private unless `--subdomain` is given. `--gateway auth` is refused without `--subdomain`. For an app, `init` runs `pnpm add --save-exact` for each selected vendor; without vendors it runs `pnpm install --frozen-lockfile`. See [apps](app.md), and the gateway references [Drive files](gdrive.md) and [sign-in](sign-in.md).

```sh
battuta-artifact init notes --project procurement --title "Site notes" \
  --description "Checklist saved in this browser" --kind app --gateway gdrive --json
battuta-artifact init quiz --project procurement --title "Quiz" \
  --description "Public quiz" --kind app --subdomain quiz-2026 --json
battuta-artifact init members --project procurement --title "Members" \
  --description "Members-only page" --kind app --subdomain members-2026 --gateway auth --json
```

`init NAME` requires `--project`, `--title` and `--description`. `--slug` defaults to NAME. Names/slugs use lowercase letters/digits separated by single hyphens. Titles/descriptions must be nonblank. Unknown projects/vendors, duplicate identities and existing destinations fail without overwriting work. The local registry must be initialized, but no server, public base URL, project selection, network or Linear access is needed.

Success returns `artifact` (identity, `status: draft`, `latest_version: 1`, `served_version: null`, revision and runtime allowlist), `directory` (actual absolute location), `guidance`, `vendors` (purpose, imports, local stylesheets, selected/required status) and `files` (relative path, purpose and sharing flag). The bundle contains HTML, the shared theme with its font and the project's colour, base CSS, inert JS, private map companion/notices and one linked CSS per resolved extension. Required capabilities are included once; live-diagram includes Mermaid. No usage guide is generated: dependency references own activation examples. CSS/fonts may load eagerly; JS stays lazy. Manually synchronize inline and companion import maps after edits. Drafts have no public delivery URLs.

```sh
battuta-artifact build --project procurement --artifact sizing --expected-revision 1 --json
battuta-artifact publish --project procurement --artifact sizing --expected-revision 2 --json
battuta-artifact rollback --project procurement --artifact sizing --to 1 --expected-revision 3 --json
```

Each build copies the current working files into the next version as a **draft**. Nothing is served from a draft. Repeat `--file relative/path` on `build` to add an explicit asset to the working set. A build needs no public base URL and returns the artifact view (`served_version`, `latest_version`) without a link. Build fails without writing a version when a file is missing, a path is invalid or a link is not allowed.

`publish` serves the newest version by publishing its draft. If the newest version is already published, it changes nothing. Older drafts cannot be published directly; use `rollback`. Publication requires the configured public base URL. Published results include `artifact.url` and `artifact.local_url`. A public base URL is not proof of delivery. How to check a static page or an app is in [verification](verification.md). Report `artifact.url`; never ask the owner to confirm it. A build result's `warnings` lists soft problems, such as a static output above the 20 MB budget; report them.

`rollback --to N` makes version N the served version: it publishes N if it is a draft, and sets every published version above N back to draft, in one transaction. Use `--project` with `--artifact` for bundles, or `--slug` for Markdown copies. Rolling back to the version already served changes nothing. Versions are never deleted or rewritten.

The served version is always the highest-numbered published version. Each version is an immutable copy in the registry's `versions/` directory, so later edits to working files never change a built version.

## Preview while editing

```sh
battuta-artifact preview --project procurement --artifact sizing --json
```

`preview` serves the artifact's working files on `127.0.0.1` and returns at once with `url` and `pid`. It shows unbuilt edits, so check the page there before `build` and `publish`. The open tab reloads when a served file changes. Only files in the artifact's file list are served; a 404 for a file not in that list names it and the `build --file` fix to add it. A listed file missing from disk returns a different 404. The server exits after 30 idle minutes; kill the `pid` to stop it sooner. `--port N` picks a fixed port (default: free port). A preview is a working check, not a published version or public link.

## Public publishing

```sh
battuta-artifact publish --project procurement --artifact sizing --public --subdomain sizing-2026 --json
battuta-artifact publish --project procurement --artifact sizing --private --json
battuta-artifact sync-public --json
```

Use `--public` only when the owner explicitly asks for a public link; otherwise publish privately. Static pages: `--subdomain` is required with `--public` (unless the artifact already keeps one) and the page is at `https://<subdomain>.<domain>/`. Apps: a public app is created with `init --subdomain`; `publish --public` is refused for a private app, and `--private` or `--subdomain` is refused for a public app (withdraw it with `deregister`). An app bound to `auth` is refused by `publish` unless it is public. The result reports the link as `public_url`. A subdomain is lowercase letters, digits and hyphens, not starting or ending with a hyphen, at most 63 characters. It is refused if another artifact or an existing DNS record already uses it.

Public static pages and public apps both send Cloudflare Web Analytics page views; nothing to add to the page.

- Public needs an `index.html` entry, no `.md`/`.markdown` files (other assets such as CSS, images and JS are fine), every `.html`/`.htm` file with a closing `</body>`, and every file at most 25 MiB. Otherwise publish is refused before anything changes. Markdown copies have no project, so address them with `publish --slug <slug>` in place of `--project` and `--artifact`; they cannot be public.
- A public artifact stays public on later `publish` and `rollback`; `--subdomain` is kept unless changed. `--private` withdraws the public link and clears its subdomain. `--public` and `--private` cannot be combined.
- Public pages must not link to private artifacts.
- Publishing or withdrawing records the change locally first, then updates the public site. If it fails with `PUBLIC_SYNC_FAILED` (exit `6`), the message names the failed step; fix its cause and run `sync-public --json` to re-deploy the whole public set. Do not republish just to retry.

For `--kind app`, the same commands also build, deploy and withdraw the app's Worker; see [apps](app.md).

## Location maps

```sh
battuta-artifact add-map --project procurement --artifact sizing \
  --map-id m_0123456789ab --slot day-1 --json
```

`add-map` draws one map from a location search into the draft's entry page, in the named `--slot` (default `main`; use one slot per map). The `map_id` comes from the `geo-service` skill and expires after 7 days. A rerun on the same slot replaces that block. The page must select `--vendor leaflet` at `init`, or the command refuses it. It works on static pages only. Usage: [Leaflet](dependencies/leaflet.md). The command writes the page only when everything succeeds. Errors: `MAP_NOT_FOUND` means run the search again; `LOCATION_UNAVAILABLE` means retry later.

## Markdown copies

```sh
battuta-artifact add-file --type markdown --file /absolute/research.md \
  --slug research --title "Research" --description "Existing research notes" --json
battuta-artifact add-file --type markdown --slug research --replace-latest --json
```

The first form requires an existing absolute regular `.md`/`.markdown` UTF-8 file, a slug, a title and a description. It copies the origin into the artifact folder as `research-v1.md` and publishes that copy immediately as version 1. The origin path and its sha256 are recorded. Adjacent files are not shared. Use only for the intended sharing scope, not private preview. Raw HTML is disabled in the Markdown viewer.

`--replace-latest` reads the recorded origin again. If its sha256 is unchanged, it reports `unchanged: true` and creates nothing. If it changed, it copies the origin as the next version (`research-v2.md`) and publishes it immediately. A missing or unreadable origin fails with exit `5` and adds no version. Use `rollback --slug research --to 1` to serve an earlier copy.

## Inspect, update and replace files

```sh
battuta-artifact list --json
battuta-artifact show procurement-sizing --json
battuta-artifact update procurement-sizing --description "Revised evidence" --expected-revision 2 --json
battuta-artifact replace-files procurement-sizing --root "<returned-directory>" \
  --entry index.html --file styles.css --file custom.js --expected-revision 3 --json
```

These commands use the **public slug**. Local inspection includes drafts and every version. `update` changes supplied metadata only. `replace-files` replaces the complete working file configuration, including unchanged desired assets and extension CSS; omitted files are left out of the next build. Project artifacts retain their managed directory and `index.html` entry. `replace-files` changes working files only; served content changes only through `build` and `publish`.

With `--root`, entry/assets are exact relative files; the entry is included automatically. Without `--root`, provide an absolute `--entry` and no additional files. Entry extensions are `.html`, `.htm`, `.md` or `.markdown`; paths reject traversal, directories and globs; a symlink is accepted only as a leaf file whose target is a regular file inside the owning project's code checkout, and is rejected otherwise (including directory symlinks, symlinked parent folders and artifacts without a project). Edits to working files are served only after `build` and `publish`. Metadata/file replacement increments revision; use `show`'s revision for guarded changes and inspect again on conflict.

Hidden paths (any dot-prefixed component, including link targets) are never served or published; unknown or hidden paths return 404 pages.

## Withdraw and recover

```sh
battuta-artifact deregister procurement-sizing --expected-revision 4 --json
```

Removes the record and mappings; subsequent requests return 404 and the index refreshes. Originals remain unchanged; in-flight streams and existing downloads cannot be recalled.

For an app, `deregister` and `deregister-project` keep its D1 database and report it as `databases_kept` (`name`, `id`). Add `--delete-data` to delete the database too; this removes its data permanently, so only use it when the owner asks.

For an app with `--storage`, they keep its R2 file bucket and its files and list it in `buckets_kept` (`name`), an additive key next to `databases_kept`. An entry for a bucket owned by another project also has `owner`; that bucket is kept even with `--delete-data`. `--delete-data` removes the Worker, then empties and removes the app's own bucket. A failure keeps the registration (`CLOUD_CLEANUP_FAILED`, exit `8`) and reports a partial deletion; run the same command again. Rollback and withdrawal never delete files.

JSON success has `ok: true`; failure has `ok: false` and `error.code`/`error.message`. Exit codes: `0` success, `2` invalid input, `3` missing artifact, `4` conflict, `5` storage/access/schema failure, `6` public sync failure (`PUBLIC_SYNC_FAILED`), `7` backend deploy failure (`DEPLOY_FAILED`), `8` cloud cleanup failure (`CLOUD_CLEANUP_FAILED`). On unavailable schema or sources (including a missing Markdown origin) report the blocker; never edit SQLite, relocate files, change services or delete existing work as a workaround.
