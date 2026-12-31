# Google Ads login: design note

Status: design note, not verified against Google. No login was performed, no consent screen was seen, and no token was
created or read. The AdLoop references are to the pinned package, read only; it is not modified.

## What AdLoop's local login asks for

- `adloop/auth.py`, `_ALL_SCOPES` (lines 30-37), lists six scopes: `analytics.readonly`, `analytics.edit`, `adwords`,
  `tagmanager.readonly`, `webmasters.readonly` and `content`.
- `_requested_scopes` (lines 398-407) returns that list. It adds the Tag Manager and Search Console write scopes only
  when `gtm.write_enabled` or `gsc.write_enabled` is set, which is off by default.
- `_oauth_flow` (line 438) builds its consent flow from `_requested_scopes`. `_verify_granted_scopes` (lines 496-517)
  rejects a consent that grants fewer scopes than were requested, so consent is rejected if any of the six is missing.
- A stored token that lacks any requested scope is discarded (line 445), and a new consent is started.

## Is an Ads-only login possible with the pinned code?

No, not through AdLoop's local OAuth login, and not without modifying AdLoop. `_ADS_SCOPES` (lines 46-47) is the
`adwords` scope alone. `_local_credentials` (line 233) receives it, and its Application Default Credentials branch uses it
(line 256). For an OAuth client file, though, it calls
`_oauth_flow(config, creds_path)` (line 251) without the scope list, and `_oauth_flow` requests and verifies all six
scopes (lines 438 and 507).

Two routes avoid that flow. Neither is verified:

- Application Default Credentials with no credentials file (`google.auth.default(scopes=...)`, line 256). The token's
  scopes are whatever the owner granted when creating it outside AdLoop, for example with `gcloud` and the `adwords`
  scope. Unverified: whether that token works with this developer token and the Google Ads API.
- A service account (`from_service_account_file(scopes=_ADS_SCOPES)`). It honours the Ads-only scope. Unverified:
  whether the Google Ads API accepts a service account for this account.

**The owner is asked.** The decision needed:

1. Accept the six-scope login for this service. The consent screen then lists Analytics, Tag Manager, Search Console and
   Merchant content access, which the Ads tools do not use.
2. Create an Ads-only token outside AdLoop (ADC or a service account, as above) and verify it with Google before use.
3. Approve a change to AdLoop's scope handling. That would be a change to the pinned package, outside this service.

## What this service does now

- A Google Ads call needs a token file at AdLoop's token path, or Application Default Credentials set for the process
  with no credentials file present. Otherwise the call is refused before AdLoop's login runs
  (`battuta_marketing/credentials.py`).
- A credentials file with no token is refused. AdLoop would otherwise open a browser login on this machine.
- Residual path: a token file that lacks a requested scope makes AdLoop discard it and start a login (line 445). The
  service does not read the token, so the check does not close that path. The login belongs on a machine with a browser,
  outside this server. That step is the owner's and was not performed here.

## Not verified

The consent screen's contents, the scopes Google grants, the token's behaviour, ADC and service-account access to the
Google Ads API, and whether the owner's Google Cloud project is set up for either route.
