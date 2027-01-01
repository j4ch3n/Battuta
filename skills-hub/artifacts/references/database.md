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
- In preview, any app with `--database` gets a local D1 (SQLite) database, the migrations
  are applied to it automatically, and the app runs the real code. No cloud access is
  needed.
- Rows written in preview are test data. They never reach the published database.
- In preview, avoid `;` and `--` inside SQL strings, and triggers: the dev migration
  splitter splits on `;` after removing comments.
- Where preview data is kept: the local D1 under the artifact's draft folder, in
  `.cloudflare/state/v3/d1`. It stays there between previews: a restarted preview
  still has its rows.
- To clear test data (only when wanted, for a clean test, or after editing a migration
  that has never been published, because preview skips files it has already recorded):
  stop this app's preview by the `pid` that `preview --json` returned; from the absolute
  draft directory returned by `init`, move `.cloudflare/state/v3/d1` aside (`mv`, rather
  than deleting it); then preview again, so the migrations run on an empty database.
  Delete the moved copy only when it is no longer needed.
- Clearing removes local test data only. It does not touch the published database or
  the local R2 files in `.cloudflare/state/v3/r2`. Never use `--delete-data` for this.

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

## Sign-ups and counts

For a sign-up, waitlist or interest list, use a public app with `init --kind app --database --signups`. The app adds `migrations/0002_sign_ups.sql`, which creates:

```sql
CREATE TABLE sign_ups (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
```

`created_at` is UTC. Visitors only leave an email, so no Google sign-in is needed. The app only collects and counts sign-ups. Sending is done later by a separate email marketing tool, not by the app or Battuta code, and the app must not promise an automatic confirmation email.

The form must say plainly, before the visitor submits, what they will be emailed about and that they can unsubscribe. The owner agrees that exact text for each page; do not present a sample as approved.

```ts
// src/server/signups.ts
import { createServerFn } from "@tanstack/react-start";
import { db } from "./db";

const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export const addSignUp = createServerFn({ method: "POST" })
  .validator((input: { email: string }) => {
    const email = input.email.trim().toLowerCase();
    if (email.length > 254 || !emailPattern.test(email)) throw new Error("Enter a valid email address.");
    return { email };
  })
  .handler(async ({ data }) => {
    const database = await db();
    await database
      .prepare("INSERT INTO sign_ups (email) VALUES (?) ON CONFLICT(email) DO NOTHING")
      .bind(data.email)
      .run();
    return { ok: true };
  });
```

- Validate the email before saving it.
- A repeat sign-up is success, not an error: the statement above does nothing for an email already on the list.
- Extra answers go in the page's own tables, not in `sign_ups`.
- Never show the list or the emails on the page.
- Leave the standard `sign_ups` table unchanged so the count works.

Test sign-ups in preview are local test data; see [the general notes](#use-it-from-server-code) on preview. Use made-up addresses such as `test@example.com`.
