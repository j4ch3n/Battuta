# Google Drive gateway

The gateway is a private Cloudflare Worker providing file RPCs to trusted Worker
service bindings. It has no public HTTP endpoint. Merging code does not deploy it.

## Owner prerequisites

- Protect the GitHub environment `gdrive-gateway-production`: allow only the
  `main` branch, require an authorized reviewer, and restrict who can dispatch
  workflows and modify the environment. Configure these protections **before**
  adding production secrets; the workflow cannot create or enforce them itself.
- Add these five environment secrets: `CLOUDFLARE_API_TOKEN`,
  `CLOUDFLARE_ACCOUNT_ID`, `GCP_ARTIFACT_PROJECT_NUMBER`,
  `GCP_ARTIFACT_PROJECT_ID`, and `GDRIVE_ARTIFACT_ROOT_FOLDER_ID`. Give the
  Cloudflare token only the access needed to deploy this Worker. Do not put
  credentials, root folder IDs, or rendered configuration in the repository,
  logs, caches, or artifacts.
- Confirm the Google setup with the owner before release. The proposed names
  are workload identity pool `workers`, provider `cloudflare`, and service
  account `gdrive-gateway@<project-id>.iam.gserviceaccount.com`. Enable the
  required Google APIs, including Drive and IAM Credentials. Configure the
  [Cloudflare federated credential](https://developers.cloudflare.com/workers/configuration/federated-credentials/google-cloud/)
  with service-account impersonation; do not use a service-account key.
- Use a Shared Drive and limit the service account's Drive access to the
  approved tree. The gateway creates a missing direct `<root>/<appId>` folder
  on first use. Concurrent first requests can create duplicate folders; subsequent
  lookups fail until the owner resolves them. Prevent external renames or moves
  during operations: folder lookup and writes are not atomic.
- Only trusted maintainers may assign service-binding props or deploy callers.
  An `appId` syntax check does not establish entitlement. Assigning another
  app's ID grants access to that app's folder.

### First Worker identity

Cloudflare assigns a Worker ID on the first deployment. Before authorizing
Drive access, the owner must establish the private Worker identity without
enabling public routes, `workers.dev`, or preview URLs. Obtain its Worker ID
from Cloudflare, then configure the Google provider to trust only that Worker
ID with `assertion.execution == 'deployed'`, using the account's `/federated`
issuer. Grant that principal `roles/iam.workloadIdentityUser` on the proposed
service account and grant the service account access only to the approved Drive
tree. Follow the current
[Cloudflare federation instructions](https://developers.cloudflare.com/workers/configuration/federated-credentials/google-cloud/)
for the identity handoff. Do not enable broad temporary trust or deploy from
this checkout as a setup check.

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
failures temporarily include exception names, messages, stacks, and causes for
debugging; these can contain credentials or private data. Restrict log access
and remove this diagnostic logging after resolving the issue. Folder lookup
failures distinguish ambiguous and non-folder matches. RPC callers
continue to receive generic errors. HTTP error diagnostics do not include request
URLs, folder or file names or IDs, credentials, content, or upstream error messages.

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

The workflow uses `envsubst` to fill in only the Google project number and
project ID in `wrangler.template.jsonc`. It supplies
`ROOT_FOLDER_ID` via a restricted temporary JSON secrets file to Wrangler.
Both are removed on success or failure. A forcibly terminated runner may not
run cleanup; GitHub-hosted runners must be ephemeral. Neither file is an
artifact or cache input.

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
