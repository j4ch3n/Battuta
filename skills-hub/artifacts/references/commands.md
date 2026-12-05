# Artifact commands

Run `battuta-artifact` from any directory. Flags are the input contract; there is no JSON/manifest input. `--json` works before or after management subcommands.

## Initialize and publish

```sh
battuta-artifact init sizing --project procurement --title "VRAM sizing" \
  --description "Sizing assumptions and evidence" --vendor chartjs --slug procurement-sizing --json
```

`init NAME` requires `--project`, `--title`, `--description` and at least one repeated `--vendor NAME`. `--slug` defaults to NAME. Names/slugs use lowercase letters/digits separated by single hyphens. Titles/descriptions must be nonblank. Unknown projects/vendors, duplicate identities and existing destinations fail without overwriting work. The local registry must be initialized, but no server, public base URL, project selection, network or Linear access is needed.

Success returns `artifact` (identity, `status: draft`, revision and runtime allowlist), `directory` (actual absolute location), `guidance`, `vendors` (purpose, imports, local stylesheets, selected/required status) and `files` (relative path, purpose and sharing flag). The bundle contains HTML, the shared theme with its font and the project's colour, base CSS, inert JS, private map companion/notices and one linked CSS per resolved extension. Required capabilities are included once; live-diagram includes Mermaid. No usage guide is generated: dependency references own activation examples. CSS/fonts may load eagerly; JS stays lazy. Manually synchronize inline and companion import maps after edits. Drafts have no public delivery URLs.

```sh
battuta-artifact publish --project procurement --artifact sizing \
  --expected-revision 1 --json
```

`publish` uses the existing project's artifact name, not its optional public slug. It validates all current runtime mappings and atomically publishes that same record. Repeat `--file relative/path` for explicit additional assets. It never resets content. Missing files fail without publication. An unchanged repeated publication does not increment revision; stale expected revisions still conflict.

Published results include `artifact.url`, `artifact.local_url`, status and revision. A configured public base URL is required before publication, not proof of delivery. Check the local URL, which serves the same content; do not fetch the public URL as a setup/publication check. Report `artifact.url`; never ask the owner to confirm it.

## Location maps

```sh
battuta-artifact add-map --project procurement --artifact sizing \
  --map-id m_0123456789ab --slot day-1 --json
```

`add-map` draws one map from a location search into the draft's entry page, in the named `--slot` (default `main`; use one slot per map). The `map_id` comes from the `geo-service` skill and expires after 7 days. A rerun on the same slot replaces that block. The page must select `--vendor leaflet` at `init`, or the command refuses it. The command writes the page only when everything succeeds. Errors: `MAP_NOT_FOUND` means run the search again; `LOCATION_UNAVAILABLE` means retry later.

## Serve existing Markdown immediately

```sh
battuta-artifact add-file --type markdown --file /absolute/research.md \
  --slug research --title "Research" --description "Existing research notes" --json
```

Requires an existing absolute regular `.md`/`.markdown` UTF-8 file, slug, title and description. This immediately creates a **published** single-file record pointing to the original. It does not initialize a bundle, wrap/copy/move the file or require a later publish. Adjacent files are not shared. Use only for the intended sharing scope, not private preview. Raw HTML is disabled in the Markdown viewer.

## Inspect, update and replace files

```sh
battuta-artifact list --json
battuta-artifact show procurement-sizing --json
battuta-artifact update procurement-sizing --description "Revised evidence" --expected-revision 2 --json
battuta-artifact replace-files procurement-sizing --root "<returned-directory>" \
  --entry index.html --file styles.css --file custom.js --expected-revision 3 --json
```

These commands use the **public slug**. Local inspection includes drafts. `update` changes supplied metadata only. `replace-files` replaces the complete file configuration, including unchanged desired assets and extension CSS; omitted files lose HTTP access. Project artifacts retain their managed directory and `index.html` entry. No file operation changes draft/publication status.

With `--root`, entry/assets are exact relative files; the entry is included automatically. Without `--root`, provide an absolute `--entry` and no additional files. Entry extensions are `.html`, `.htm`, `.md` or `.markdown`; paths reject traversal, directories and globs; a symlink is accepted only as a leaf file whose target is a regular file inside the owning project's code checkout, and is rejected otherwise (including directory symlinks, symlinked parent folders and artifacts without a project). Original-file edits need no command and are live once published. Metadata/file replacement increments revision; use `show`'s revision for guarded changes and inspect again on conflict.

Hidden paths (any dot-prefixed component, including link targets) are never served or published; unknown or hidden paths return 404 pages.

## Withdraw and recover

```sh
battuta-artifact deregister procurement-sizing --expected-revision 4 --json
```

Removes the record and mappings; subsequent requests return 404 and the index refreshes. Originals remain unchanged; in-flight streams and existing downloads cannot be recalled.

JSON success has `ok: true`; failure has `ok: false` and `error.code`/`error.message`. Exit codes: `0` success, `2` invalid input, `3` missing artifact, `4` conflict, `5` storage/access/schema failure. On unavailable schema or sources report the blocker; never edit SQLite, relocate files, change services or delete existing work as a workaround.
