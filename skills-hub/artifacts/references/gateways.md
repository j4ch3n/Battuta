# Gateways

A gateway is a shared Worker that owns one integration. An app reaches it through
a binding that `battuta-artifact` generates for the app. Do not write gateway
bindings yourself.

## Google Drive (`env.GDRIVE`)

Use it for large file upload and download only, bound with `--gateway gdrive`. It
is not app data storage: the browser keeps small app data, and a database is not
available yet. A public app may bind it too.

Call the binding from server code in `src/server/`:

- `env.GDRIVE.listFiles()`: list the files in this app's folder.
- `env.GDRIVE.statFile(name)`: metadata for one file. Metadata has `name`,
  `contentType`, byte `size` and ISO 8601 `modifiedTime`.
- `env.GDRIVE.downloadFile(name)`: read one file as a stream.
- `env.GDRIVE.uploadFile(name, byteStream, contentType)`: create the file, or
  replace the file with the same name.
- `env.GDRIVE.deleteFile(name)`: move the file to Trash.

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
