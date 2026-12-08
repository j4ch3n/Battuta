# Colab machine tools setup

The Colab machine tools let CoS manage Colab sessions and let the ML worker start Colab jobs. They
run on the main bundle host (Linux). The influencer bundle does not include them.

The release runbook installs the `battuta-colab` wheel and the `battuta-colab` service. This guide
covers what the owner must prepare so the service can run jobs: the Colab CLI, the Colab sign-in,
the Google Cloud writer key, and the Hugging Face token.

## Prerequisites

- Main bundle installed, with `battuta-colab` on `PATH`.
- Google Colab CLI version `0.8.1` with `keyrings.cryptfile==1.3.9` in its uv tool environment.
  Follow the main-bundle release instructions: reuse a compatible installation, stop if an
  existing environment is incompatible, or install on a fresh host with source builds allowed
  for the source-only keyring dependency. The keyring is required for sign-in storage on
  headless hosts. The tools call the CLI as `colab`, from `~/.local/bin`.
- A Google account with Colab access. GPU and TPU runtimes depend on the account's entitlement.
- A Google Cloud project, `battuta-ml`, with the bucket `battuta-ml-colab`.

## Keyring unlock for the Colab CLI (owner)

The Colab CLI keeps its sign-in in an encrypted file keyring (`keyrings.cryptfile`), which has no
system keyring on a headless host. The keyring password must reach only the `colab` process, so
store it in an owner-only file and load it through a wrapper:

1. Create `~/.config/colab-cli/cryptfile/unlock.env` with mode `600`. It holds one line, with no
   `export`, because systemd reads it as an `EnvironmentFile`:

   ```bash
   umask 077
   printf 'KEYRING_CRYPTFILE_PASSWORD=%s\n' '<keyring password>' > ~/.config/colab-cli/cryptfile/unlock.env
   chmod 600 ~/.config/colab-cli/cryptfile/unlock.env
   ```

2. Create `~/.config/colab-cli/cryptfile/colab.sh`. The wrapper runs `colab` in a subshell, so the
   password is exported only to that process:

   ```bash
   colab() (
       set +x
       set -a
       . "$HOME/.config/colab-cli/cryptfile/unlock.env" || return
       set +a
       command colab "$@"
   )
   ```

3. Load the wrapper in interactive shells that run Colab commands, for example by adding
   `. "$HOME/.config/colab-cli/cryptfile/colab.sh"` to `~/.bashrc`. Use `colab` only through the
   wrapper; a plain `colab` call without it cannot unlock the keyring.

The `battuta-colab` service runs `colab` as a child process, so it needs the same variable in its
own environment. Add a user-service drop-in, then restart the service:

```bash
systemctl --user edit battuta-colab.service
```

```ini
[Service]
EnvironmentFile=/home/<user>/.config/colab-cli/cryptfile/unlock.env
```

```bash
systemctl --user restart battuta-colab.service
```

Do not put the password in the release environment file, in service unit files, or in chat. The
packaged service unit does not load this file by default; the drop-in is the owner's step until
the unit generator provides it.

## Colab sign-in (owner)

Sign in once on the host, from a terminal that can show the sign-in link, through the wrapper:

```bash
colab whoami
```

If the default flow cannot complete over SSH, use Application Default Credentials with the four
scopes the Colab CLI needs, as in the Colab CLI's own documentation. Then the CLI is used with
`colab --auth=adc ...`. Do not run `colab auth` to fix a CLI sign-in: it signs the VM, not the CLI.

Check the sign-in without starting a runtime:

```bash
colab sessions
```

The command should print the sessions list, or `No active sessions found on server.`.

## Writer key for job results (owner)

Jobs write results to `gs://battuta-ml-colab` with a service account that can read and write objects
in that bucket only:

1. Create the service account `battuta-ml-writer` in `battuta-ml`.
2. Grant it `roles/storage.objectUser` on `battuta-ml-colab`. `objectCreator` alone is not enough,
   because the upload also checks for existing objects.
3. Create a JSON key and save it as `~/.config/battuta/ml/gcs-writer.json` with mode `600`.

Do not commit the key, paste it into chat, or copy it into the repository. Your organisation may
block key creation with the `iam.disableServiceAccountKeyCreation` policy. If so, an administrator
must allow it for this project, and the policy should be turned back on after the key exists.

## Hugging Face token (owner)

Datasets come mainly from Hugging Face. Store a read token in `~/.config/battuta/ml/hf.env`:

```bash
umask 077
printf 'HF_TOKEN=%s\n' '<token>' > ~/.config/battuta/ml/hf.env
chmod 600 ~/.config/battuta/ml/hf.env
```

Jobs receive the token from the environment; it never appears in scripts, job records or logs.

## Service endpoint

The service listens on `http://127.0.0.1:8906/mcp` (Streamable HTTP). After the services are
activated, check that the MCP handshake answers:

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://127.0.0.1:8906/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"healthcheck","version":"0"}}}'
```

The expected result is `200`. Any other status means the service is not running or the port is taken.

## What the service keeps

- Job records, scripts and logs live under `~/.local/state/battuta-ml/jobs/`. Each job keeps its
  copied script and run log until the owner removes the job folder.
- The Colab CLI keeps its sign-in under `~/.config/colab-cli/`.
- The writer key and the Hugging Face file stay under `~/.config/battuta/ml/`, owner-only.

## Not covered here

- Installing the release wheels and services: see [release setup](../RELEASE.md).
- Delivering the writer key and token to the VM at job start, and syncing results from the bucket
  to the host: follow-up work on the worker-ml slice.
