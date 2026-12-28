# Drive files (Google Drive gateway)

Use the `gdrive` gateway to upload and download files when the owner asks for them to
be kept in Google Drive, such as exports or documents they want to open from Drive.
File size alone does not choose it: files the app keeps for itself, 25 MB each
recommended, go in [file storage](file-storage.md) (`--storage`). It is not app data
storage: keep light personal values in [the browser](browser-storage.md) and shared
records in the [database](database.md).

## Enable

```sh
battuta-artifact init --project procurement --artifact checklist --kind app --gateway gdrive \
  --title "Checklist" --description "Checklist with uploads" --json
```

Available to private and public apps. Preview uses an in-memory fake and never
touches real Drive files.

## Methods

Call the binding from server code in `src/server/`:

- `env.GDRIVE.listFiles()`: list the files in this app's folder.
- `env.GDRIVE.statFile(name)`: metadata for one file: `name`, `contentType`, byte
  `size` and ISO 8601 `modifiedTime`.
- `env.GDRIVE.downloadFile(name)`: read one file as a stream.
- `env.GDRIVE.uploadFile(name, byteStream, contentType)`: create the file, or replace
  the file with the same name.
- `env.GDRIVE.deleteFile(name)`: move the file to Trash.

## File names

- Files are flat. Use a plain name with no `/` or `\`, no control characters, and
  not `.` or `..`. Other names fail.
- Address files by exact name. The gateway does not take Drive IDs or paths.
- Shortcuts and Google-native files are not followed.

## Reads, writes and errors

- Gateway errors are generic. A failed call is an error, not proof that data is
  missing. Before treating a failed `downloadFile` as "no file yet", call
  `listFiles()` and confirm the name is absent.
- Duplicate or ambiguous matches fail rather than picking one.
- `uploadFile` replaces a file with the same name, so save the whole file each time.
- `deleteFile` moves the file to Trash; it is not permanently removed.
- Lookups and writes are not atomic. Do not rely on two saves to the same name
  racing safely.

Shared gateway trust is in [gateways](gateways.md).
