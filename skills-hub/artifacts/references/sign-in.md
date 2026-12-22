# Google sign-in (auth gateway)

Use sign-in when several people use one app and it must remember each person's
records between visits. Sign-in is what identifies the person, so pair it with the
[database](database.md). Sign-in is available only for public apps.

Private apps and private pages are already protected by Cloudflare Access, set up
automatically. Do not add `--gateway auth` to a private app; it is refused, and
private access needs no wiring.

## Enable

```sh
battuta-artifact init --project procurement --artifact members --kind app \
  --subdomain members-2026 --gateway auth --title "Members" --description "Members-only page" --json
```

`init` refuses `--gateway auth` without `--subdomain`, and `publish` refuses it for a
private app. A public app is created with `--subdomain` at `init`. See
[commands](commands.md#public-publishing).

## Starter files

These are already in the app. Do not change `src/routes/api/auth/$.ts`.

- `src/routes/api/auth/$.ts` forwards `/api/auth/*` to the gateway.
- `src/server/auth.ts` exports `currentUser()`. It returns
  `{ user: { id, name, email, image }, session: { id, expiresAt } }`, or `null` when
  the reader is signed out or not active.
- `src/components/SignInScreen.tsx`: `<SignInScreen title="…" subtitle="…" />`. Show
  it when `currentUser()` is `null`. `SignIn.tsx` is the Google button it uses.

```tsx
const user = await currentUser();
if (!user) return <SignInScreen title="Members" subtitle="Sign in with Google" />;
```

## Users

- New users start disabled. The owner activates each one outside the app, so a new
  user gets no session until then. Such a user lands on a pending page.
- Key the app's own data by `user.id`. Do not key it by email.
- `env.AUTH.getUsersByIds(ids)` returns up to 100 `{ id, name, image, enabled }` entries
  with no email. Use it to show names for stored user IDs. Call it from server code only.
- `env.AUTH.getSession(...)` is what `currentUser()` uses; do not call it from the page.

## Preview

Preview signs in one fixed preview user and never touches a real account or the
auth database. Test the signed-in and signed-out screens in preview; test real
sign-in only on the public link, with the owner.

Gateway rules shared with other gateways are in [gateways](gateways.md).
