# File storage (R2)

Use file storage for files the app itself keeps: uploads that people send and that
must come back on a later visit, in any browser. Each app that turns it on gets its
own R2 bucket. Static pages cannot use it. Small values stay in
[the browser](browser-storage.md), shared records go in the [database](database.md),
and files the owner wants in Google Drive use [gdrive](gdrive.md).

## Enable

```sh
battuta-artifact init --project procurement --artifact gallery --kind app --storage \
  --title "Gallery" --description "Photos people upload" --json
```

`--storage` is off by default and is refused for static pages. `init` adds the file
routes, the access rule and types (`src/routes/files/$.ts`, `src/server/files.ts`,
`src/server/access.ts`, `src/storage.d.ts`).
The Worker sees the bucket as `FILES`.

## File size

- **25 MB per file is the recommended size.** Plan the app and its content around it.
- A larger image or video: suggest compressing it, resizing it or re-encoding it
  first, or decline that file. Size alone does not move a file to Drive.
- At upload time 25 MB is a soft limit. A larger upload is not rejected for size:
  it is saved, and the reply carries a `notice`.
- The real limit is Cloudflare's request size limit: about 100 MB on the Free and Pro
  plans. Whether it differs on the owner's plan is unverified. Cloudflare refuses a
  larger upload before the app sees it. The live upload over 25 MB has not been run.

## Calls

Call the file API from the browser at the app's base path, for example
`` `${import.meta.env.BASE_URL}files/${key}` ``. These are the only operations:

- `PUT files/<key>`: stream the file as the request body. Send `Content-Length`;
  without it the reply is `411`, because uploads are streamed, never buffered. Reply
  `201` with `saved`, `key` and `size`.
- `GET files/<key>`: read one file; `404` when it does not exist.
- `GET files/`: list files, with `limit` (default 100, at most 1000), `prefix` and
  `cursor`. The reply has `truncated` and, when more follow, `cursor`.
- `DELETE files/<key>`: remove one file.

Keys are paths of up to 1024 bytes with no empty, `.` or `..` part, no backslash and
no control character. `PUT` and `DELETE` are accepted only from the app's own origin;
any other request gets `403`. Reads are served with `sandbox` and `nosniff`, so an
uploaded file never renders as a page of the app. Who may do what is decided by the
access rule below.

## Who may use the files

`canAccessFile(request, action, target)` in `src/server/access.ts` is the app's own
rule. The file routes call it on the server for every request, before the bucket is
touched. `action` is `list`, `read`, `write` or `delete`; `target` is the file key, or
the requested `prefix` (empty when none) for a list. Only an explicit `true` allows;
`false`, a thrown error or no result is a `403` and nothing is read or written. The
same-origin check on `PUT` and `DELETE` still applies on top of the rule.

- A **public** app starts refusing everything, so its files stay unreachable until the
  app's code allows them. A private app starts allowing, because Cloudflare Access
  protects its host; whether Access covers the file routes live has not been run.
- Hiding a button is not access control; the rule is.
- Allowing anonymous writes lets anyone fill or overwrite the app's files. Do not allow
  `write` or `delete` without knowing who is asking.
- To keep each signed-in user's files apart, have the rule check that the key (or, for
  a list, the requested prefix) starts with a prefix built from that user's ID, and
  refuse a list that asks for no prefix. The sign-in session example for this is not
  included: it has not been verified against the auth gateway.

## Preview and publish

- Preview runs the file API locally with a nameless `FILES` binding. Files are kept
  in the app folder's `.cloudflare/` state and nothing is sent to Cloudflare for
  them. To keep the local runtime from fetching its `Request.cf` data from
  Cloudflare, preview sets `CLOUDFLARE_CF_FETCH_ENABLED=false` for the vite process
  only. That switch is undocumented by Cloudflare and relies on the miniflare version
  the starter lockfile pins. `Request.cf` values in preview are placeholders, so do not
  build logic that reads them.
- Publish creates the app's bucket, `battuta-app-<registry id>` (never the slug), if
  it is missing, before the Worker goes live. If that fails, publish returns
  `DEPLOY_FAILED` and the version stays a draft. A private app's host routes the exact
  `files` path and `files/*` to the Worker; for a public app the Worker serves its own
  host. Whether Cloudflare Access covers these private routes with no bypass is a live
  check that has not been run.

## Rollback and withdrawal

- Rollback switches code and keeps the files.
- `deregister` and `deregister-project` keep the files and report the bucket under
  `buckets_kept` (`name`; an `owner` too when another project owns it), next to
  `databases_kept`. The registry record is gone afterwards, so keep that name.
- `--delete-data` is the only way to delete files. It removes the Worker, then empties
  and removes the app's bucket. If emptying or removal fails, the app stays registered
  and the output reports a partial deletion; deleted files cannot be restored, so run
  the same command again once the cause is fixed. A bucket owned by another project
  is kept even with `--delete-data`.
- Use `--delete-data` only when the owner asks. See [app](app.md#withdrawal).
