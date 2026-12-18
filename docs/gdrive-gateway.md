# Google Drive gateway

The gateway is a private Cloudflare Worker providing file RPCs to trusted Worker
service bindings. It has no public HTTP endpoint. Merging code does not deploy it.

## Owner prerequisites

- Protect the GitHub environment `gdrive-gateway-production`: allow only the
  `main` branch, require an authorized reviewer, and restrict who can dispatch
  workflows and modify the environment. Configure these protections **before**
  adding production secrets; the workflow cannot create or enforce them itself.
- Add these six environment secrets: `CLOUDFLARE_API_TOKEN`,
  `CLOUDFLARE_ACCOUNT_ID`, `GDRIVE_ARTIFACT_ROOT_FOLDER_ID`,
  `GDRIVE_CLIENT_ID`, `GDRIVE_CLIENT_SECRET`, and `GDRIVE_REFRESH_TOKEN`. Give the
  Cloudflare token only the access needed to deploy this Worker. Do not put
  credentials, root folder IDs, or rendered configuration in the repository,
  logs, caches, or artifacts.
- The owner supplies OAuth credentials and a refresh token for the personal
  Google account with the required Drive API access. The OAuth grant is not
  restricted to the configured folder; the Worker enforces that boundary.
  The gateway creates a missing direct `<root>/<appId>` folder
  on first use. Concurrent first requests can create duplicate folders; subsequent
  lookups fail until the owner resolves them. Prevent external renames or moves
  during operations: folder lookup and writes are not atomic.
- Only trusted maintainers may assign service-binding props or deploy callers.
  An `appId` syntax check does not establish entitlement. Assigning another
  app's ID grants access to that app's folder.

## Trusted caller binding

Only a maintainer who controls the caller's deployment may assign its fixed
`appId`. For example, in the caller's Wrangler configuration:

```jsonc
{
  "services": [
    {
      "binding": "APP_FILES",
      "service": "gdrive-gateway",
      "props": { "appId": "app-a" },
    },
  ],
}
```

Call `env.APP_FILES.listFiles()`, `statFile(name)`, `downloadFile(name)`,
`uploadFile(name, byteStream, contentType)`, or `deleteFile(name)`. Props are
provided by the binding, never an RPC argument. Missing or malformed props
fail closed.

Artifact app callers are bound by `battuta-artifact`, which generates each app's
binding when it deploys the app and sets `props.appId` to the artifact's slug. App
authors cannot set `appId` or other binding fields, so that generator is the only
place that assigns it. An app binds the gateway only for large file upload and
download, optionally with `--gateway gdrive`; it is not app data storage. Public
apps may bind it too.

Files are flat, direct children addressed by exact name, not Drive IDs or
paths. Names cannot be empty, dot segments, contain separators, or contain
control characters. Shortcuts and Google-native resources are not followed.
Metadata contains only `name`, `contentType`, byte `size`, and ISO 8601
`modifiedTime`. Downloads stream a response; uploads stream bytes and replace
an existing same-name file or create a new one. Deletion moves the file to
Trash. Duplicate matching names and incomplete searches fail rather than
choosing a result. External changes can race a lookup.

## Diagnostics

Enable Worker observability in Cloudflare to inspect gateway error logs. Failed
Google requests log the operation (`search`, `create_folder`, `upload`, `download`, or `delete`),
HTTP status, and an allowlisted Google error reason when available. Unknown,
malformed, or oversized error responses are reported as `unknown`. Transport
failures include the error name and a message with known credentials redacted;
such messages may still contain other private information. Restrict log access.
Folder lookup failures distinguish ambiguous and non-folder matches. RPC
callers continue to receive generic errors. Upstream HTTP error bodies are
reduced to allowlisted reasons.

## Manual release

After the owner confirms prerequisites and approves a release, dispatch
**Deploy Google Drive gateway** on `main`. There is no revision input: the
workflow checks out the SHA captured by the dispatch. It runs the frozen
install, type generation, package tests, type checks and a
dummy-config dry run before the protected deployment job receives secrets.
Releases are serialized. The deployment job rechecks the current remote `main`
SHA after approval; if it changed, start a new dispatch rather than rerunning
the stale one. Main can still advance between this check and the deployment;
coordinate merges during the release window.

The workflow validates all credentials before syncing the four Worker secrets,
then deploys. For local development, supply `GDRIVE_ARTIFACT_ROOT_FOLDER_ID`,
`GDRIVE_CLIENT_ID`, `GDRIVE_CLIENT_SECRET`, and `GDRIVE_REFRESH_TOKEN` in the
gitignored `artifact-cf/gdrive-gateway/.dev.vars`. Never commit credentials.

### Post-release acceptance — owner only

Record these live checks separately from local verification, after an
authorized release:

1. With two separately assigned callers, upload the same filename with
   different bytes. Each caller can list, inspect and download only its own
   file; attempts to access the other app's unique filename fail.
2. Check download headers before consuming the body. Compare the received
   bytes, overwrite a file, and compare again. Trash each file and confirm it
   no longer appears.
3. Confirm an unassigned binding fails, no public endpoint exists, and a merge
   alone does not deploy. Record the release SHA and results without recording
   credentials or private content.
