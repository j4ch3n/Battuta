# Sign-in (auth gateway)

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
  it when `currentUser()` is `null`. It uses `SignIn.tsx`, which holds the Google
  button and the email-code form.

```tsx
const user = await currentUser();
if (!user) return <SignInScreen title="Members" subtitle="Sign in" />;
```

## Sign-in options

- **Continue with Google** opens Google's sign-in.
- **Email code** has two steps. Step 1: the reader enters an email and presses
  "Email me a code", and the gateway sends a six-digit code to it. Step 2: the reader
  enters the code and presses "Sign in". "Send a new code" asks for another code.
- Both options call the app's `/api/auth/*` routes.
- The code send answers the same way for any address, so the screen never shows
  whether an account exists. Sends are capped per address, per client IP and per day.
  A capped send gets the same reply and no mail, so a code that never arrives may be
  capped.
- If the owner has not set up the mail key, the code send fails, the form says the
  code could not be sent, and Google still works.

## Users

- New users start disabled, whichever option they use. The owner activates each one
  outside the app, so a new user gets no session until then. Such a user lands on a
  pending page.
- Key the app's own data by `user.id`. Do not key it by email.
- `env.AUTH.getUsersByIds(ids)` returns up to 100 `{ id, name, image, enabled }` entries
  with no email. Use it to show names for stored user IDs. Call it from server code only.
- `env.AUTH.getSession(...)` is what `currentUser()` uses; do not call it from the page.

## Preview

Preview signs in one fixed preview user and never touches a real account or the
auth database. Preview sends no mail: the code send answers as it does for any
address, and the code step signs in the same fixed preview user. Test the signed-in
and signed-out screens in preview; test real sign-in, Google and email code, only on
the public link, with the owner.

Gateway rules shared with other gateways are in [gateways](gateways.md).
