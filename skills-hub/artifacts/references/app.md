# Apps

Use an app when the page must respond to the user: client routes, server
functions, or data kept in the same browser. Otherwise use the default `static`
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
| `src/project.css`                        | battuta (init) | Project colour.                                                                                    |
| `src/vendor/<name>.css`                  | battuta (init) | Vendor styles for catalog vendors.                                                                 |
| `public/licenses/`                       | battuta (init) | Licence notices for catalog vendors.                                                               |
| `src/gateways/<name>.d.ts`               | battuta (init) | Types for a bound gateway, such as `gdrive` or `auth`.                                             |
| `migrations/`                            | author         | Database migrations, with `--database`. Applied in name order.                                     |
| `src/server/db.ts`, `src/database.d.ts`  | battuta (init) | `db()` returns the app's database, with `--database`.                                              |
| `.battuta/`                              | battuta        | Generated config, rewritten for each preview and build. Do not edit.                               |
| `_build/`                                | reserved       | Must not exist in source. Build refuses it.                                                        |
| `node_modules/`, `dist/`, `.cloudflare/` | tooling        | Installed or generated. Never stored in versions.                                                  |

Built output is `_build/site/`. Its shell is `_build/site/index.html`.

## Routes and server functions

- Put pages in `src/routes/` (file-based TanStack routes). Mark each route
  `ssr: false`. The shell must stay route-neutral: without the flag, unknown
  deep links fail to hydrate.
- Put server code in `src/server/`. Define each function with `createServerFn`
  and check its input with `.validator()`. The example in the starter returns the
  server time and stores nothing.
- Server functions run in the app's Worker. A private app's server functions
  reach the Worker only through the private link, behind Access. Browsers calling
  them from another site are refused.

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

## Saving data in the browser

Use the starter's pattern: `usehooks-ts` `useLocalStorage` with
`initializeWithValue: false`, and a key built from the base path. The starter's
`storageKey(import.meta.env.BASE_URL, name)` helper does this.

- Data stays in one browser. Another browser or person starts empty. Say so to the
  user. Do not promise shared or cross-device data.
- Private apps share one origin with other apps. Keep the base-path prefix so
  keys do not collide.
- Keep stored data small. Cookies follow the same one-browser limit.
- Do not store large files in the browser. Use the `gdrive` gateway instead.

## Packages

Library and package choices are in [libraries and data](capabilities.md).

Keep the lockfile. Build installs with `--frozen-lockfile`.

## Size

The static output has a soft budget of 20 MB. Build warns above it and still
succeeds; the warning appears in `warnings` of the build output.

- Prefer on-demand chunks (`import()`) over one large bundle.
- For large media, use an existing, stable CDN URL instead of bundling the file.
  Do not load the app's own scripts from a CDN.

## Gateways

Bind `gdrive` only for large file upload and download, with `--gateway gdrive`.
It is not app data storage. A public app may bind it too. The gateway's methods
and trust rule are in [gateways](gateways.md).

Bind `auth` with `--gateway auth` for Google sign-in. It needs a public app
(`--subdomain`). The app gets the sign-in route, `currentUser()` and a sign-in
button; see [gateways](gateways.md#sign-in-envauth).

## Preview

```sh
battuta-artifact preview --project procurement --artifact notes --json
```

Preview runs the app in `vite dev` on a free local port and returns a `url` and a
`pid`. Gateways are in-memory fakes, so preview needs no credentials and never
touches real Drive files. It stops after 30 minutes; stop it sooner with
`kill <pid>`. Preview is a working check, not a publication. Check the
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

## Database

Add `--database` at `init --kind app` to give the app a D1 database. It is
refused for static pages. Write schema changes in `migrations/` as new numbered
files, such as `0002_notes.sql`. Use `db()` from `src/server/db.ts` to reach the
database in server code.

- Publish creates the database `battuta-app-<slug>`, or uses one of that name, and
  applies the version's migrations before it deploys. A failed migration returns
  `DEPLOY_FAILED` and the version stays a draft; fix the migration in a new version.
- Migrations only add. Rollback switches code, not schema, so an earlier version
  can run against a newer schema. Never edit or delete a migration that has been
  published.
- Preview applies the migrations to a local database on its own; it needs no
  cloud access.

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

## Recovery

- `DEPLOY_FAILED`: read the message. The cause is usually a Cloudflare error or a
  missing credential. Report the blocker to the operator, then run `publish` again
  once it is fixed. Do not publish the front end by hand or edit Cloudflare.
- `CLOUD_CLEANUP_FAILED`: the app is still registered and still served. Report the
  blocker, then run the same `deregister` again once the cause is fixed.
- If `battuta-project remove` stops with a cleanup error, the project is kept.
  Clear the cause first; do not delete the project folder.
