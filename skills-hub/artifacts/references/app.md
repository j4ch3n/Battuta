# Apps

Use an app when the page must respond to the user: client routes, server
functions, data kept in the same browser or a database, files the app keeps,
sign-in, or files kept in Drive. Otherwise use the default `static`
kind. An app is private by default. It is served only behind the private host's
Cloudflare Access login. `--subdomain` makes it public; see [commands](commands.md).

For what apps support and must decline, see the capability table in
[the artifacts skill](../SKILL.md).

## Layout

`init --kind app` creates the working folder below. Use these paths exactly. Do
not rename or move them.

| Path                                     | Owner          | Use                                                                                                |
| ---------------------------------------- | -------------- | -------------------------------------------------------------------------------------------------- |
| `package.json`                           | author         | The app's entry and dependencies. Pin exact versions.                                              |
| `cloudflare.config.ts`                   | author         | Compatibility date, flags, entrypoint, and the author's own bindings and variables.                |
| `vite.config.ts`                         | starter        | Reads the `BATTUTA_*` variables. Keep that wiring.                                                 |
| `src/`, `public/`, `test/`               | author         | App code, static files and tests.                                                                  |
| `src/theme.css`, `public/fonts.js`       | battuta (init) | Shared theme and font loader.                                                                      |
| `public/favicon.svg`                     | battuta (init) | Battuta B icon for the browser tab.                                                                |
| `src/project.css`                        | battuta (init) | Project colour.                                                                                    |
| `src/vendor/<name>.css`                  | battuta (init) | Vendor styles for catalog vendors.                                                                 |
| `public/licenses/`                       | battuta (init) | Licence notices for catalog vendors.                                                               |
| `src/gateways/<name>.d.ts`               | battuta (init) | Types for a bound gateway, such as `gdrive` or `auth`.                                             |
| `migrations/`                            | author         | Database migrations, with `--database`. Applied in name order.                                     |
| `src/server/db.ts`, `src/database.d.ts`  | battuta (init) | `db()` returns the app's database, with `--database`.                                              |
| `src/routes/files/$.ts`, `src/server/files.ts`, `src/storage.d.ts` | battuta (init) | The file API and the `FILES` binding type, with `--storage`. |
| `.battuta/`                              | battuta        | Generated config, rewritten for each preview and build. Do not edit.                               |
| `_build/`                                | reserved       | Must not exist in source. Build refuses it.                                                        |
| `node_modules/`, `dist/`, `.cloudflare/` | tooling        | Installed or generated. Never stored in versions.                                                  |

Built output is `_build/site/`. Its shell is `_build/site/index.html`.

## Capabilities

Each capability has its own reference. Enable the ones the content needs with the
flags in [the artifacts skill](../SKILL.md#capabilities).

- [Routes and server functions](server-functions.md)
- [Browser storage](browser-storage.md)
- [Database (D1)](database.md)
- [File storage (R2)](file-storage.md)
- [Drive files (gdrive)](gdrive.md)
- [Google sign-in (auth)](sign-in.md)
- [Data and asset files](static-files.md)

## `cloudflare.config.ts`

`battuta-artifact` generates the app's Worker. Authors write the app code and set
only the author's own settings: `compatibilityDate`, `compatibilityFlags`,
`entrypoint`, and any own bindings or variables. The build generates these values
and rejects any build whose output differs from them:

- `name` (`battuta-app-<slug>`), routes or custom domain, `workers.dev` and
  preview URLs (both off);
- gateway bindings, each scoped to this app's slug.

Do not set these keys. Build fails when the resolved Worker config differs from
what battuta-artifact expects.

## Packages

Library and package choices are in [libraries and data](capabilities.md).

Keep the lockfile. Build installs with `--frozen-lockfile`.

## Size

The static output has a soft budget of 20 MB. Build warns above it and still
succeeds; the warning appears in `warnings` of the build output.

- Prefer on-demand chunks (`import()`) over one large bundle.
- For large media, use an existing, stable CDN URL instead of bundling the file.
  Do not load the app's own scripts from a CDN.

## Preview

```sh
battuta-artifact preview --project procurement --artifact notes --json
```

Preview runs the app in `vite dev` on a free local port and returns a `url` and a
`pid`. Gateways are in-memory fakes, so preview needs no credentials and never
touches real Drive files. It stops after 30 minutes; stop it sooner with
`kill <pid>`. With `--storage`, preview keeps files in a local store and sends nothing
to Cloudflare for them; it sets `CLOUDFLARE_CF_FETCH_ENABLED=false` for the vite
process (an undocumented switch that relies on the pinned miniflare version), and
`Request.cf` values in preview are placeholders. Preview is a working check, not a publication. Check the
app as [verification](verification.md) describes.

## Build

```sh
battuta-artifact build --project procurement --artifact notes --expected-revision 1 --json
```

Build works on a temporary copy of the working folder. It:

1. refuses a `_build/` folder in source;
2. writes the deploy config and installs with `pnpm install --frozen-lockfile`;
3. type-checks, runs the tests and runs `vite build`;
4. verifies the resolved Worker config in the output;
5. checks the Cloudflare deploy with a dry run, using no credentials;
6. stores the new version as a draft with `_build/site/` and `_build/output/`.

If a step fails, no version is kept and the error names the step. Fix that step
and build again. Read `warnings` in the result, for example the size warning.

## Publish

```sh
battuta-artifact publish --project procurement --artifact notes --expected-revision 2 --json
```

Publish deploys the Worker first, tagged `v<N>` on Cloudflare. It then serves the
front end from the version. A failed deploy returns `DEPLOY_FAILED` (exit `7`), and
the version stays a draft.

- **Private app:** `artifact.url` is the private link. `artifact.local_url` serves
  only the front end.
- **Public app:** `artifact.url` is the public URL.
- Public publishing rules, including which flags are refused for a private or
  public app, are in [commands](commands.md#public-publishing).

## Rollback

```sh
battuta-artifact rollback --project procurement --artifact notes --to 1 --expected-revision 3 --json
```

Rollback reactivates the Worker tagged `v<M>` and serves version M's front end, so
both change together. If the tag cannot be activated, nothing changes and the
command returns `DEPLOY_FAILED`. Build and publish a new version instead.

## Withdrawal

`deregister` (and `deregister-project` for each app in the project) deletes the app's route (private) or custom domain (public), then the
Worker, then the record. If cleanup fails, nothing is removed and the command
returns `CLOUD_CLEANUP_FAILED` (exit `8`).

An app's database is kept by default, and the output lists it under
`databases_kept` with its `name` and `id`. Pass `--delete-data` to delete it as
well; that removes the app's data permanently. A later app with the same slug and
`--database` reuses a kept database.

An app with `--storage` keeps its file bucket the same way, listed under
`buckets_kept` next to `databases_kept`; the registry record is gone afterwards, so
note the bucket name. Withdrawing and rolling back keep the files. `--delete-data`
removes the Worker, then empties and removes the bucket; a failure keeps the
registration and reports a partial deletion, so run it again. See
[file storage](file-storage.md).

## Recovery

- `DEPLOY_FAILED`: read the message. The cause is usually a Cloudflare error or a
  missing credential. Report the blocker to the operator, then run `publish` again
  once it is fixed. Do not publish the front end by hand or edit Cloudflare.
- `CLOUD_CLEANUP_FAILED`: the app is still registered and still served. Report the
  blocker, then run the same `deregister` again once the cause is fixed. With
  `--delete-data` the message may say a file bucket was partly deleted; deleted files
  cannot be restored.
- If `battuta-project remove` stops with a cleanup error, the project is kept.
  Clear the cause first; do not delete the project folder.
