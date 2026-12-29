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
routes, the access rule, the file client and types (`src/routes/files/$.ts`,
`src/server/files.ts`, `src/server/access.ts`, `src/client/files.ts`, `src/storage.d.ts`).
The Worker sees the bucket as `FILES`.

## File size

- **25 MB per file is the recommended size.** Plan the app and its content around it.
- A larger image or video: suggest compressing it, resizing it or re-encoding it
  first, or decline that file. Size alone does not move a file to Drive.
- At upload time 25 MB is a soft limit. A larger upload is not rejected for size:
  it is saved, and the reply carries a `notice`.
- The real limit is Cloudflare's request size limit: about 100 MB on the Free and Pro
  plans. Whether it differs on the owner's plan is unverified. Cloudflare refuses a
  larger upload before the app sees it. Uploads above 25 MB passed in the owner's signed-in run (C3). An over-100 MB upload returned `413 Payload Too Large` (owner's report).

## Calls

Use the app's file client, `src/client/files.ts`, for every read, list, write and
delete. It is the first and default way to work with files; do not call the HTTP API
directly. The client exports:

- `upload(key, body, contentType)`: write one file. The body is a `Blob`, `ArrayBuffer`,
  typed array or string; streams are not accepted. Resolves with the server's size notice for files over 25 MB, when
  it sends one. A file too large is reported as too large and not saved; a lost
  connection is reported as "could not confirm it was saved", so check with `list` or
  `read` before retrying.
- `read(key)`: read one file; returns the `Response`. The server answers a missing file with `404`.
- `list(options)`: list files with `prefix`, `limit` (default 100, at most 1000) and
  `cursor`. Returns `files`, `truncated` and, when more follow, `cursor`.
- `remove(key)`: delete one file.

The client refuses an empty key, an empty segment (a leading, trailing or doubled `/`), or a `.` or `..` segment before any request is sent.

The client itself was not run against live Cloudflare. The descriptions above come from its source, not from a live run.

### Raw HTTP API (reference only)

The client calls these operations on `<base>files/<key>`. Use them only to understand
the wire format or to debug; app code should call the client.

- `PUT files/<key>`: stream the file as the request body. Send `Content-Length`;
  without it the reply is `411`, because uploads are streamed, never buffered. Reply
  `201` with `saved`, `key` and `size`.
- `GET files/<key>`: read one file; `404` when it does not exist.
- `GET files/`: list files, with `limit` (default 100, at most 1000), `prefix` and
  `cursor`. The reply has `truncated` and, when more follow, `cursor`.
- `DELETE files/<key>`: remove one file.

Keys are paths of up to 1024 bytes with no empty, `.` or `..` part, no backslash and
no control character. A request whose path has an empty part, such as `files/reports/`
or `files//a`, gets `400` for read, write and delete; it never addresses `reports`. `PUT` and `DELETE` are accepted only from the app's own origin;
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
  protects its host; signed-in file operations passed under Access in the owner's run. On `fa-live-test-296d`, unauthenticated `GET files/` and `GET files/?prefix=x` returned `302` to the Access login (raw check). A path-by-path no-bypass check was not run. The storage app's own page, opened signed in, was not run (owner's report).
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
  host. The no-bypass Access coverage of these private routes was not checked path by
  path (see Who may use the files); bare `files` and deeper paths were not run.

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
