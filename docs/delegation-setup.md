# Worker delegation setup

Workers delegate planning, implementing, research and review to headless Claude Code and
Antigravity (`agy`) runs through `pi-harness-delegate@0.9.0`. Each run is a separate harness
session on the worker host. See [workers](workers.md) for how a worker uses it.

## Prerequisites

- The `claude` binary on the worker's `PATH`, signed in by the host operator.
- The `agy` binary on the worker's `PATH`, signed in with `agy acp --login` by the host operator.
- Each is a private credential: keep both private and out of releases.

## Model table and effort

`config/assignment-lifecycle.yaml` defines `delegate.models` and `delegate.effort`
(see [assignments](assignments.md#lease-lifecycle) for the settings shape and sync flow):

- `delegate.models` maps each worker type with delegation rows (`coder` for `plan`, `implement`,
  `review`; `researcher` for `plan`, `research`, `review`) to `{ harness, model }`, where
  `harness` is `claude` or `agy`.
- `delegate.effort` maps each assignment difficulty (`easy`, `medium`, `hard`, `hail_mary`) to
  reasoning effort (`low`, `medium`, `high`, `xhigh`).
- The worker chooses only the run's mode, scope and objective; the extension resolves the
  harness, model and effort from the synced settings table.

## Source installation

Run the normal worker setup; it installs the pinned package and creates the `implement`,
`research`, `review` and `plan` templates under the worker's private
`.pi/delegate/templates/` when missing. Existing templates are left unchanged;
to pick up a source change, move the private file aside and rerun setup.

```sh
uv run --project scripts/bot_setup --locked battuta-bot-setup configure --root . --role worker
```

## Harness skills

The worker manifest's `[harness] skills` list names skills that setup copies from the skill catalog (independent of the
bot's own skill selection) into each delegated harness's user skills directory: Claude Code's `~/.claude/skills/` (or
`$CLAUDE_CONFIG_DIR` when set) and the Antigravity CLI's `~/.gemini/antigravity-cli/skills/`, so every delegated run on the host can use them. Files already present are left
unchanged; to pick up a source change, move the host copy aside and rerun setup. Research
runs use the `research` template, which names the `research` skill.

## Document service

A worker's `[harness] mcp` list names the servers its delegated runs can call. Setup registers
`battuta-doc` and `speech` for the researcher and coder workers, and their review runs use the same list:

- Claude Code: added to the user configuration with `claude mcp add-json` (timeout 1020000 ms,
  above the service's 15-minute blocking cap). An existing entry is kept.
- Antigravity: setup writes the worker's `.pi/harness-mcp.json`. The Antigravity proxy sends
  those servers on each ACP session, so they apply to that worker's runs only. The ACP session has
  no timeout setting, so none is set for Antigravity.

CoS, Manager and the coder and researcher Pi workers also declare `battuta-doc` under `[bot] mcp`, so
setup writes it into their own `.pi/mcp.json`. See [document service setup](doc-service-setup.md).

## Working directory for assignment runs

The worker manifest lists `pi-harness-delegate` under `[packages] pi_library`: Pi installs it but does not
load its own extension. The worker extension loads it instead and runs its `delegate` tool with the
assignment's project as the working directory, for every harness. The tool's optional `cwd` (an absolute
path) selects one of:

- the project's registered code folder, `~/.battuta/projects/<project>/code`, which must be a real
  directory next to a `project.yaml` (the default when `cwd` is omitted);
- a worktree that `git worktree list` shows for that code folder;
- the bound assignment's work folder, `~/.battuta/projects/<project>/work/<assignment_id>`.

Any other folder is refused before anything starts. A resumed session (`sessionId`) must belong to the
bound assignment and runs in the folder where it started.

Every run also gets these directories pre-approved, so edits and path-checked commands in them need no
permission request. Entries are resolved to real paths, and entries missing on the host are skipped, so
one list serves Linux hosts and macOS development hosts. `XDG_*` variables are not read.

| Directory                                          | Why                                                                        |
| -------------------------------------------------- | -------------------------------------------------------------------------- |
| The project code folder                            | A worktree's git data lives there, so commits from a worktree write to it. |
| The assignment work folder                         | Deliverables the assignment produces, whatever the run's folder.           |
| `os.tmpdir()`, `/tmp`, `/var/tmp`                  | Temporary files from test runners, build tools and delegated harnesses.    |
| `/dev/shm`, `/run/user/<uid>`                      | Linux shared memory and per-user runtime files (sockets, locks).           |
| `~/.cache`, `~/.local/share`, `~/.npm`             | Linux tool caches and stores (`uv`, `pip`, Playwright, `pnpm`, `npm`).     |
| `/private/tmp`, `/var/folders`, `~/Library/Caches` | The macOS equivalents, for development hosts.                              |

Everything else in the package behaves as documented: modes and templates (including the worker's own,
where `{{cwd}}` is that folder), run records and transcripts. `/delegate` typed by a person
still runs in the worker's own directory. A session that is not bound to an assignment, or a project or
folder that cannot be validated, fails before anything starts; no default directory is used. A bot
without the package, such as the influencer, has no `delegate` tool.

The harness loads the folder's own configuration: Claude Code reads its `CLAUDE.md` (or `AGENTS.md` when
neither the folder nor any directory above it has a `CLAUDE.md`), `.claude/` settings, hooks and agents. That
configuration runs with the worker's privileges, so register only projects the host operator trusts.
Claude Code also reads `CLAUDE.md` from every directory above the working directory, so none should
exist in `~/.battuta/projects`, `~/.battuta` or the home directory: it would apply to every project.

The worker extension loads the package installed in its own bot profile (`.pi/npm/node_modules/pi-harness-delegate/`)
and wraps its `delegate` tool; it does not register the deprecated `claude_delegate`. If the package is missing or fails to
load, the worker logs an error naming the path and registers no delegation tools. Recheck both after changing the
package pin.

## How runs execute

The worker starts every harness through a small launcher shipped beside its extension
(`dist/harness-launcher.js` in a release, `assignment-worker/harness-launcher.ts` from source), which
runs the harness in its own process group so the worker can stop it and everything it started. Each
harness runs through a proxy shipped the same way: Claude Code through `dist/claude-proxy.js`
(`assignment-worker/claude-proxy.ts`), which the package runs in place of `claude`, and Antigravity
through `dist/agy-proxy.js` (`assignment-worker/agy-proxy.ts`), which speaks ACP to `agy acp`. Both
proxies print the stream output the package expects and connect back to their worker over the same
permission bridge. A `delegate` call returns once the run has started.
The worker keeps working while the run continues, and receives its questions, permission requests and
result as messages. Each message starts a new turn when the worker is idle. Pi delivers it only after the
worker's current tool calls end, so while a run is active the worker refuses a shell `sleep` longer than
60 seconds. `/delegate` typed by a person has no worker to answer it, so any request that needs
approval is denied at once, as with `claude -p`.

## Concurrent and stalled runs

- A worker may have up to `delegate.max_runs` runs at once (see `config/assignment-lifecycle.yaml`). The
  package's own host-wide `maxConcurrent` limit still applies on top.
- `delegate` returns a run id. `delegate_reply`, `delegate_status` and `delegate_stop` take it as `runId`;
  without it, status and stop cover every run, and guidance is refused while more than one run is active.
- Fan-out (`resumeFanout`) is refused. Call `delegate` once per mode instead.
- Activity is any progress update from the package, any message from the run, or any reply the worker
  sends it. While a question or permission request waits for the worker, the run is not counted as silent.
- A run silent for `delegate.inactivity_timeout` (5 minutes) is stopped: it is asked to stop, given 10
  seconds, then its process group is killed and its exit confirmed. It is then resumed once, from its
  session, in a fresh process in the same folder, and the worker is told without starting a turn.
- No replacement starts when the processes did not exit, the run reported no session, the run was being
  stopped, the session is no longer bound to the assignment, or the run was already resumed once. The run
  then fails, and the worker receives the failure as a turn-starting message.
- A template's `timeout:` remains a separate wall-clock limit on each run.

## Permissions

Runs use the `edit` tier for implementing and `readonly` for planning and review.

- A readonly run never edits files, whatever the worker answers.
- A request that is not pre-approved goes to the worker. Examples are a shell command that the harness
  does not allow, a folder outside the pre-approved list, web access, or a question from the run.
- An unanswered request is denied after 3 minutes, and the run continues with its best judgment.
- Extra directories that a model passes in `addDirs` outside the run's folder are refused at once,
  because no one is there to confirm them.

Project-level Claude settings are ignored for an untrusted workspace, so to pre-approve
commands the host operator must add them to the user-level Claude Code settings or trust
the worker workspace deliberately. `danger` is never used by workers.

## Installation checks: no model calls

```sh
command -v claude && claude --version
command -v agy
profile=bots/worker-coder   # or bots/worker-researcher
test -f "$profile/.pi/npm/node_modules/pi-harness-delegate/package.json"
grep -q '"extensions": \[\]' "$profile/.pi/settings.json"
templates="$HOME/.battuta/pi-bots/worker-1/.pi/delegate/templates"
test -f "$templates/plan.md" && test -f "$templates/review.md"
test -f "$templates/implement.md"   # coder; a researcher has research.md instead
```

For a researcher, also check the shared research skill for each harness:

```sh
test -f "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/research/SKILL.md"
test -f "$HOME/.gemini/antigravity-cli/skills/research/SKILL.md"
```

Missing output means setup is incomplete; stop rather than starting workers. For releases,
inspect the equivalent files inside the installation, plus the worker's harness proxies and launcher, from the
installation root:

```sh
test -f bots/worker-coder/.pi/extensions/assignment-worker/dist/claude-proxy.js
test -f bots/worker-coder/.pi/extensions/assignment-worker/dist/agy-proxy.js
test -f bots/worker-coder/.pi/extensions/assignment-worker/dist/harness-launcher.js
```

## Separate manual functional check

With normal worker authentication and a test-only assignment, confirm that the worker runs
an implement delegation, then a separate fresh review delegation with specific objectives,
and reports from their summaries. Do not use production assignments for this check.
