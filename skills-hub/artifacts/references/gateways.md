# Gateways

A gateway is a shared Worker that owns one integration. An app reaches it through
a binding that `battuta-artifact` generates for the app. Do not write gateway
bindings yourself.

## Google Drive (`env.GDRIVE`)

Use it for large file upload and download only, bound with `--gateway gdrive`. It
is not app data storage: keep small values in the browser, and shared records in the
app's database (`--database`). A public app may bind it too.

Call the binding from server code in `src/server/`:

- `env.GDRIVE.listFiles()`: list the files in this app's folder.
- `env.GDRIVE.statFile(name)`: metadata for one file. Metadata has `name`,
  `contentType`, byte `size` and ISO 8601 `modifiedTime`.
- `env.GDRIVE.downloadFile(name)`: read one file as a stream.
- `env.GDRIVE.uploadFile(name, byteStream, contentType)`: create the file, or
  replace the file with the same name.
- `env.GDRIVE.deleteFile(name)`: move the file to Trash.

## Sign-in (`env.AUTH`)

Use it for Google sign-in, bound with `--gateway auth`. It is public-only: `init`
and `publish` refuse it for a private app, so the app needs `--subdomain`. Users
start disabled, and the owner activates each one outside the app, so a new user
gets no session until then.

The starter files for `auth` are already in the app:

- `src/routes/api/auth/$.ts` forwards `/api/auth/*` to the gateway. Do not change it.
- `src/server/auth.ts` exports `currentUser()`, a server function that returns
  `{ user: { id, name, email, image }, session: { id, expiresAt } }`, or `null` when
  signed out or not active.
- `src/components/SignInScreen.tsx` is the full-page sign-in screen:
  `<SignInScreen title="…" subtitle="…" />`. Show it when `currentUser()` is `null`;
  keep how sign-in works off the screen.
- `src/components/SignIn.tsx` is the Google button it uses.

Call the binding from server code only:

- `env.AUTH.getSession({ cookie, authorization })` is what `currentUser()` uses.
- `env.AUTH.getUsersByIds(ids)` returns up to 100 `{ id, name, image, enabled }`
  entries with no email. Use it to show names for stored user IDs.

Key the app's own data by `user.id`. Preview signs in a fixed preview user and never
touches a real account.

## File names

- Files are flat. Use a plain name with no `/` or `\`, no control characters,
  and not `.` or `..`. Other names fail.
- Address files by exact name. The gateway does not take Drive IDs or paths.
- Shortcuts and Google-native files are not followed.

## Errors and missing data

- Gateway errors are generic. A failed call is an error, not proof that data is
  missing.
- Before treating a failed `downloadFile` as "no data yet", call `listFiles()` and
  confirm the name is absent.
- Duplicate or ambiguous matches fail rather than picking one.

## Writes

- `uploadFile` replaces a file with the same name, so save the whole value each time.
- `deleteFile` moves the file to Trash; it is not permanently removed.
- Lookups and writes are not atomic. Do not rely on two saves to the same name
  racing safely.

## Trust

Shared gateway Workers, such as `gdrive-gateway`, are trusted, already-released
dependencies. When an artifact uses one, don't test the gateway's access control or
behaviour; check only the artifact's own code and how it calls the gateway.
