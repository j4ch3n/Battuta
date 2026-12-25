# Auth gateway

Sign-in for public artifact apps, with a separate user pool for each app. Sign-in
offers Google and an email code.
Private apps never use this gateway: Cloudflare Access already authenticates them.
Sign-in users are stored in a shared D1 database (`AUTH_DB`) that belongs to the
gateway, not to the app. An app's own domain data lives in its app database.

## Components

| Component       | Package                     | Public?                                 | Holds secrets |
| --------------- | --------------------------- | --------------------------------------- | ------------- |
| `auth-gateway`  | `artifact-cf/auth-gateway`  | No route and no `workers.dev`; RPC only | Yes           |
| `auth-callback` | `artifact-cf/auth-callback` | `auth.<public domain>`, two paths       | No            |
| `AUTH_DB`       | D1 database `auth-db`       | Bound only to `auth-gateway`            | —             |

`AUTH_DB` also holds `_email_sends`, the ledger that the email-code send caps count.

`auth-callback` receives Google's callback and forwards it unmodified to
`auth-gateway`. It also renders the `/pending` page. Every other path on
`auth.<public domain>` returns `404`.

The pending page exists only for a registered, enabled app: `/pending` returns `404`
unless its `app` query names one. `auth-callback` asks `auth-gateway` for that app's
origin; the origin comes from `_platform_apps`, never from the query. The page's
**Sign out** button posts to the app's
`/api/auth/pending-sign-out`, which clears every `ba-` auth cookie for the app and
redirects to the app's home. Google then shows its account chooser on the next
sign-in.

## Trust model

- Service-binding props are the root of trust. Only `battuta-artifact`, which holds
  the account's Cloudflare token, deploys app Workers and sets their props. Anyone
  who can deploy a Worker on the account can impersonate any app; this matches
  gdrive-gateway.
- `auth-gateway` still validates props: it rejects a missing or malformed `appId`,
  an origin that is not `https://<label>.<public domain>`, and a provider list that
  has an unknown or repeated provider or lacks `google`. The only allowed lists are
  `["google"]` and `["google", "email-code"]`.
- The `battuta-artifact` token can reach `AUTH_DB` because D1 permissions are
  account-wide. Nothing in the design depends on keeping it out; `battuta-artifact`
  never issues SQL against `AUTH_DB`.
- Secrets live only on `auth-gateway`. Never log secrets, cookies, session tokens,
  OAuth tokens, or URLs on callback paths.

## App identity

- The app's `appId` is its artifact slug. Its table prefix is `app_` followed by the
  slug with `-` replaced by `_`, so slug `notes` uses `app_notes_user`,
  `app_notes_session`, `app_notes_account` and `app_notes_verification`.
- Slug reuse is allowed. Deleting an app leaves its user pool, so a later app with the
  same slug inherits those users and their unexpired sessions.

## Owner prerequisites

1. Fresh start only: create the D1 database once, before the first release, and keep
   its ID. Later releases reuse it; never create it again, because it holds every
   app's users:

   ```sh
   pnpm exec wrangler d1 create auth-db
   ```

   The Worker configs hold no deployment values. The deploy script fills them from
   three environment values, none of them secret:
   - `AUTH_DB_ID`: the new database ID.
   - `BATTUTA_PUBLIC_ARTIFACT_BASE_URL`: the public apps' origin, the same value
     `battuta-artifact` uses. Its host becomes `PUBLIC_DOMAIN`, and the callback
     host is `auth.<public domain>`.
   - `AUTH_EMAIL_FROM`: the sender address for sign-in codes, on a domain you control
     and have verified with the email provider.

   For a release, add all three as variables of the `auth-production` environment. The
   workflow reads them as `vars.*` in that environment's job, so a repository variable
   of the same name also resolves, with the environment value taking precedence. For a
   deploy by hand from the host, put them in `.env.prod`.

2. Create the GitHub environment `auth-production`. Restrict it to `main`, require a
   reviewer, and add these secrets before the first release:
   `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`, `AUTH_MASTER_SECRET`,
   `OAUTH_PROXY_SECRET`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `RESEND_API_KEY`.
   The workflow reads `secrets.*` in the same environment job, so a repository secret of
   the same name also resolves, with the environment value taking precedence.
   `AUTH_MASTER_SECRET` and `OAUTH_PROXY_SECRET` must be different values.
   The Cloudflare token needs Account → Workers Scripts → Edit, Account → D1 → Edit
   (migrations on `auth-db`), and Zone → Workers Routes → Edit on the public domain's
   zone (the `auth.<public domain>` custom domain).
3. In Google Cloud Console, add the redirect URI
   `https://auth.<public domain>/api/auth/callback/google` and publish the consent
   screen. In Testing mode, only listed test users can sign in.
4. Give the artifacts host's Cloudflare token D1 Edit permission, so `battuta-artifact`
   can create app databases.
5. Dispatch **Deploy Cloudflare Worker** on `main` with option `auth`. See
   [Cloudflare Worker release](cloudflare-workers-release.md).

Public apps use `auth.<public domain>` for sign-in. Users who are not yet enabled are
redirected to `auth.<public domain>/pending`.

## Email-code sign-in

Email-code is a second sign-in option beside Google. Every app that uses sign-in is
deployed with `email-code` in its providers, so the option is on for each of them.

- **Required settings:** `RESEND_API_KEY` (a secret) and `AUTH_EMAIL_FROM` (the `from`
  address of the code email, a variable) are both required for every gateway. The
  deploy fails if either is unset or empty. For local development, put them in
  `.dev.vars` (see `.dev.vars.example`).
- **Misconfigured gateway:** a gateway with `RESEND_API_KEY` or `AUTH_EMAIL_FROM`
  missing or empty is misconfigured as a whole. It refuses every app request, so
  Google sign-in fails there too. The error names the missing setting only and never includes
  a value.
- **Code:** six digits, valid for 10 minutes, stored hashed, usable once, and refused
  after five wrong guesses. The send route answers only sign-in codes. Password-reset,
  email-verification, change-email and verify-email routes answer `404` and send
  nothing.
- **Caps:** each send that goes out is recorded in `_email_sends`, and the caps count
  those rows. A send over a cap is not sent or recorded.
  - 5 sends per address per hour, `EMAIL_CODE_MAX_PER_ADDRESS_PER_HOUR`.
  - 20 sends per client IP per hour, across addresses, `EMAIL_CODE_MAX_PER_IP_PER_HOUR`.
  - 80 sends per UTC day across all addresses, IPs and apps, `EMAIL_CODE_MAX_PER_DAY`.
  - Sends to one address are at least 60 seconds apart. This gap is fixed in code and
    is not a setting.
  - Each cap is a setting in the gateway's `wrangler.jsonc`. An invalid value makes
    code sends fail; Google sign-in is not affected.
- **One user per email:** a Google login and a code sign-in for the same address use
  one user. A verified Google login links to that user.
- **Exception:** a Google login for an address that Google reports as unverified is
  refused with `account_not_linked` when the address already has a user. No Google link
  is made to that user, and the reader lands on `/pending` with a neutral message.
- **Revoked link:** when a code sign-in proves the address, a Google link made earlier
  while the address was unverified is removed.
- **Neutral responses:** the send answers the same way for a known and an unknown
  address. A refused Google sign-in shows the general failure page: title "Sign-in
  didn't complete", body "We couldn't sign you in. Go back to the app and try again, or
  use another sign-in option if there is one." It names no fix. Neither response says
  whether an account exists.

## Activating users

Each app's user table has an `enabled` column (`1` or `0`). New users get the app's
`default_user_active` value. Run admin SQL against the shared database from a folder
with no Wrangler config, so `wrangler` finds `auth-db` by name. Dates are ISO 8601 text, so "now" is
`strftime('%Y-%m-%dT%H:%M:%fZ','now')`. Substitute the app slug in table names.

```sh
pnpm exec wrangler d1 execute auth-db --remote --command "SELECT app_id, origin, default_user_active, enabled, updated_at FROM _platform_apps ORDER BY created_at DESC"
```

```sql
-- Apps and switches
UPDATE _platform_apps SET default_user_active = 1, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE app_id = 'notes';
UPDATE _platform_apps SET enabled = 0, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE app_id = 'notes';

-- Users awaiting activation, activate, disable and drop sessions
SELECT id, email, name, createdAt FROM app_notes_user WHERE enabled = 0 ORDER BY createdAt DESC;
UPDATE app_notes_user SET enabled = 1, updatedAt = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE email = 'alice@example.com';
UPDATE app_notes_user SET enabled = 0, updatedAt = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE email = 'alice@example.com';
DELETE FROM app_notes_session WHERE userId = (SELECT id FROM app_notes_user WHERE email = 'alice@example.com');

-- Optional cleanup
DELETE FROM app_notes_session WHERE expiresAt < strftime('%Y-%m-%dT%H:%M:%fZ','now');
DELETE FROM app_notes_verification WHERE expiresAt < strftime('%Y-%m-%dT%H:%M:%fZ','now');
```

Run the `UPDATE` and `DELETE` statements with `--command` the same way as the query above.

## Diagnostics

Worker observability is enabled on both Workers. Inspect errors in the Cloudflare
dashboard and restrict access to those logs. Do not paste callback URLs, which carry
OAuth codes, cookies, or session tokens, into logs, tickets, or chat. Report only the
Worker name, the route class (for example `callback` or `pending`), and the status.

## Post-release acceptance (owner only)

Record these results with the release SHA. Do not record credentials or session data.

1. Publish a test public app with `--gateway auth --database`. Sign in with Google,
   confirm `/pending` appears, activate the user with the SQL above, and sign in again.
2. Confirm the session cookie is host-only on the app's domain and that a second app
   does not accept it.
3. Confirm `auth.<public domain>` returns `404` for anything except the callback and
   the pending page, and that `auth-gateway` has no route.
4. Delete the test app without `--delete-data` and confirm its database remains.
