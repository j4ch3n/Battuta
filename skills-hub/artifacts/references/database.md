# Database (D1)

Use the database for multi-person use: records several people share and that must be
remembered between visits, across browsers and devices. Pair it with
[sign-in](sign-in.md) on a public app, so each record belongs to a person. Private
apps have no sign-in, so the app cannot tell people apart there. Static pages cannot
use the database.

## Enable

```sh
battuta-artifact init --project procurement --artifact notes --kind app --database \
  --title "Notes" --description "Shared notes" --json
```

`--database` is refused for static pages. Publish creates the database
`battuta-app-<slug>` (or reuses one of that name) and applies the migrations before
the Worker goes live.

## Files

| Path                          | Use                                                                            |
| ----------------------------- | ------------------------------------------------------------------------------ |
| `migrations/NNNN_<name>.sql`  | Schema. Applied in name order. `0001_init.sql` is the starter file.           |
| `src/server/db.ts`            | `db()` returns the app's D1 database. Server code only; it is async.          |
| `src/database.d.ts`           | Binding type. Generated; do not edit.                                          |

## Use it from server code

```ts
// src/server/notes.ts
import { createServerFn } from "@tanstack/react-start";
import { db } from "./db";

export const listNotes = createServerFn({ method: "GET" }).handler(async () => {
  const database = await db();
  const { results } = await database
    .prepare("SELECT id, body FROM notes ORDER BY id")
    .all<{ id: number; body: string }>();
  return results;
});
```

- Bind every value with `.bind(...)`. Never build SQL by joining user input into the string.
- Call `db()` inside each function; do not keep the database in a module variable.
- In preview, the migrations are applied to a local database automatically. No cloud
  access is needed.

## Schema changes

- Migrations only add. Write each change as a new numbered file, such as
  `0002_notes_tags.sql`.
- Never edit or delete a migration that has been published. Rollback switches code,
  not schema, so an older version can run against a newer schema.
- A failed migration makes publish return `DEPLOY_FAILED`, and the version stays a
  draft. Fix the migration in a new version.

## Data ownership and withdrawal

- Keep a user's rows under their user ID once [sign-in](sign-in.md) is enabled.
- Withdrawing an app keeps its database and reports it under `databases_kept`.
  `--delete-data` deletes the data permanently; use it only when the owner asks.
  An app with `--storage` also reports its file bucket under `buckets_kept`; see
  [file storage](file-storage.md). See [app](app.md#withdrawal).
