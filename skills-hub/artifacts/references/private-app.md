# Private apps

Use a private app when the page must remember users' changes between visits.
Otherwise use the default `static` kind. A private app is served only behind the
private host's Cloudflare Access login. It cannot be published with `--public` yet.

## Layout

`init` with `--kind private-app --gateway gdrive` creates:

- the front-end files at the artifact root, as for a static page;
- `api/`, a Cloudflare Worker starter with its own `package.json`, lockfile,
  `wrangler.jsonc`, `src/` and `test/`;
- `api/src/gateways/gdrive.d.ts`, the types for the gateway binding.

`init` runs `pnpm install --frozen-lockfile` in `api/`. Keep the lockfile; build
installs from it.

## Front end and backend

- Call the backend with relative URLs, for example `fetch("api/items")`. The page
  is served under `/artifacts/a/<slug>/`, and the backend answers `api/` under the
  same path, so the same calls work in preview and after publishing.
- Keep front-end files out of `api/`. Build rejects an `api/` folder that holds
  front-end files.
- Put Worker code in `api/src` and its tests in `api/test`. Build runs the tests.
- The backend is protected by Cloudflare Access at the edge, which authenticates every
  request before the Worker runs. The Worker does not check identity itself.

## `api/wrangler.jsonc`

You may set compatibility and other Worker options. Do not set these keys:
`name`, `routes`, `route`, `services`, `workers_dev`, `preview_urls`,
`account_id` or `custom_domain`. Build rejects them. `battuta-artifact`
generates them for each deploy, including the gateway bindings. Each binding is
scoped to this artifact's slug, so the app cannot choose another folder.

## Preview

```sh
battuta-artifact preview --project procurement --artifact notes --json
```

Preview starts `wrangler dev` on a free local port and proxies `api/` to it. The
gateway is an in-memory fake, so preview needs no Cloudflare credentials and never
touches real Drive files. Saved data lasts only while the preview runs. Real saves
are checked after publishing.

## Where to check it

- **Before publishing:** check backend behaviour in `preview`, where `api/` calls
  reach the local backend and the fake gateway.
- **After publishing:** the local URL (`artifact.local_url`) serves only the front
  end. Its `api/` calls fail there by design, so "could not load" on the local URL
  is not a defect. Check saving and reloading through the private link
  (`artifact.url`) in a browser signed in to Cloudflare Access.

## Build, publish, rollback and withdrawal

- `build` installs, type-checks, runs the backend tests and dry-runs the Worker
  deploy, all from a temporary copy of the new version. No credentials are used.
  If a step fails, no version is kept and the error names the step. Fix that
  step and build again.
- `publish` deploys the backend Worker first. The front end is published only if
  that deploy succeeds. A failed deploy returns `DEPLOY_FAILED` (exit `7`) and the
  version stays a draft.
- `rollback --to M` reactivates the backend version tagged `vM` on Cloudflare, then
  serves M's front end. Interface and backend change together. If the tag can't be
  activated, nothing changes (`DEPLOY_FAILED`); build and publish instead.
- `deregister` and `deregister-project` delete the app's Worker and route first,
  then remove the record. If cleanup fails, nothing is removed and the command
  returns `CLOUD_CLEANUP_FAILED` (exit `8`).

## Recovery

- `DEPLOY_FAILED`: read the message. The cause is usually a Cloudflare error or a
  missing credential. Report the blocker to the operator, then run `publish` again
  once it is fixed. Do not publish the front end by hand or edit Cloudflare.
- `CLOUD_CLEANUP_FAILED`: the app is still registered and still served. Report the
  blocker, then run the same `deregister` again once the cause is fixed.
- If `battuta-project remove` stops with a cleanup error, the project is kept.
  Clear the cause first; do not delete the project folder.
