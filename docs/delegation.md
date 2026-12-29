# Worker delegation

Coder and researcher workers delegate planning, implementation, research, and review
to headless Claude Code and Antigravity sessions. Workers use `pi-harness-delegate`
through the assignment-worker extension; Influencer has no `delegate` tool.

The worker's own Pi model is separate from the delegated model.

## Model and effort resolution

`config/assignment-lifecycle.yaml` defines:

- `delegate.models`: worker type and mode → `{ harness, model }`, with harness
  `claude` or `agy`. Coder modes are `plan`, `implement`, and `review`;
  researcher modes are `plan`, `research`, and `review`.
- `delegate.effort`: difficulty (`easy`, `medium`, `hard`, `hail_mary`) →
  reasoning effort (`low`, `medium`, `high`, `xhigh`).

The worker chooses mode, scope, and objective. The extension resolves harness,
model, and effort from synced settings, not a model-supplied choice. See
[assignment settings](assignments.md#lease-lifecycle) for sync behavior.
Mode templates live under the private `.pi/delegate/templates/`; existing
templates are preserved. Research templates name the `research` skill.

## Harness MCP servers

`[harness] mcp` selects delegated servers independently of the bot's `[bot] mcp`.
Coder and researcher harnesses receive `battuta-doc`, `battuta-location` and `studio`, including in
review mode. ML worker harnesses receive `colab-machines` and `studio`. Setup writes each worker's private `.pi/harness-mcp.json`, which both
Claude Code and Antigravity runs read; setup does not register these servers in any
shared Claude Code configuration. The document server's 1020000 ms timeout sits above
its 15-minute blocking cap. Delegated Claude sessions use only the worker's
`.pi/harness-mcp.json` selections, ignoring user and project MCP settings.

The Antigravity proxy sends each worker's private `.pi/harness-mcp.json` servers
on every ACP session, scoped to that worker's runs, not global configuration.
ACP has no per-server timeout setting.

`[harness] skills` similarly selects host-user skills independently of bot
skills. Claude Code reads `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/`;
Antigravity reads `~/.gemini/antigravity-cli/skills/`. These copies are shared
across delegated runs on the host, and configuration preserves existing files.

## Working directory for assignment runs

The manifest lists `pi-harness-delegate` under `[packages] pi_library`, so Pi
installs it without loading its extension. The worker extension loads the package
and binds `delegate` to the assignment's project. Its optional `cwd` may be any
absolute path to an existing directory that the supervisor sends; it is resolved to
its real path. When `cwd` is omitted, the run uses the project's registered code folder,
`~/.battuta/projects/<project>/code`, which must be a real directory next to a `project.yaml`.
Relative paths, missing paths and files are refused before launch. A resumed `sessionId`
must belong to the bound assignment and keeps its original working directory.

The following directories are also pre-approved for edits and path-checked
commands. Paths are resolved to real paths; missing entries are skipped.
`XDG_*` variables are not read.

| Directory                                          | Why                                                                        |
| -------------------------------------------------- | -------------------------------------------------------------------------- |
| The project code folder                            | A worktree's git data lives there, so commits from a worktree write to it. |
| The assignment work folder                         | Deliverables the assignment produces, whatever the run's folder.           |
| `os.tmpdir()`, `/tmp`, `/var/tmp`                  | Temporary files from test runners, build tools and delegated harnesses.    |
| `/dev/shm`, `/run/user/<uid>`                      | Linux shared memory and per-user runtime files (sockets, locks).           |
| `~/.cache`, `~/.local/share`, `~/.npm`             | Linux tool caches and stores (`uv`, `pip`, Playwright, `pnpm`, `npm`).     |
| `/private/tmp`, `/var/folders`, `~/Library/Caches` | The macOS equivalents, for development hosts.                              |

`addDirs` entries are also pre-approved for the run, as folders within the commission the
supervising worker holds. The code does not check commission scope; it checks only that each
entry is an existing absolute directory. The run's own folder is left out of this list, even when
an `addDirs` entry or a fixed folder resolves to it (`preapprovedDirs` in
`assignment-worker/delegation-cwd.ts`).

For worker tool calls, run templates come only from the package and the worker's private `.pi/delegate/templates/`.
Every run folder counts as untrusted for the package, so templates in the folder's own `.pi/`
never load: they could raise a run's permission tier or run a host command. This does not
affect access to the folder or which requests need approval.

Package modes, run records, and transcripts otherwise behave unchanged.
`{{cwd}}` in templates is the selected folder. In a worker session a typed `/delegate` or
`/claude` is not registered, so it starts no run, whatever its arguments (including `rerun` and
`resume`); runs come only from the delegate tool, which takes its harness and model from the
lifecycle table. Worker tool calls fail before launch if the
session has no bound assignment or its project or folder cannot be validated;
there is no fallback directory.

Documented inference from the SDK type comments, not runtime-tested: Claude Code loads the
run folder's `CLAUDE.md`, `.claude/` settings, hooks, and agents. Project configuration runs
with the worker's privileges, so choose only a `cwd` whose Claude configuration you accept.
Claude Code keeps its own workspace trust, separate from the package's; see
[Permissions](#permissions). To edit another folder while working in the project, name it in
`addDirs` and keep `cwd` on the project.

The run folder is the explicit `cwd` when one is given, resolved to its real path. Otherwise
it is the project's code folder.

Claude Code also reads ancestor `CLAUDE.md` files. Keep them out of
`~/.battuta/projects`, `~/.battuta`, and the home directory, where they would
affect every project.

The worker loads `.pi/npm/node_modules/pi-harness-delegate/` from its own profile.
If loading fails, it logs the path and registers no delegation tools. Recheck
package loading and tool registration after changing the pin.

## How runs execute

Each run starts in its own process group, allowing the worker to stop the harness
and its children. The launcher and proxies ship beside the worker extension:

| Component         | Source                                  | Release                    |
| ----------------- | --------------------------------------- | -------------------------- |
| Launcher          | `assignment-worker/harness-launcher.ts` | `dist/harness-launcher.js` |
| Claude Code proxy | `assignment-worker/claude-proxy.ts`     | `dist/claude-proxy.js`     |
| Antigravity proxy | `assignment-worker/agy-proxy.ts`        | `dist/agy-proxy.js`        |

The Claude proxy runs in place of `claude`; the Antigravity proxy speaks ACP to
`agy acp`. Both emit the package's expected stream format and use the same worker
permission bridge.

`delegate` returns once the run starts. The worker continues handling mail and
receives questions, permission requests, and results as messages. Each message
starts a turn when the worker is idle, after current tool calls finish.
While a run is active, shell `sleep` calls longer than 60 seconds are refused.

A worker session has no typed `/delegate`, so no interactive run can ask for approval; a
request from a delegate-tool run is answered through the worker's messages, as above.

## Concurrent and stalled runs

- A worker can run up to `delegate.max_runs` sessions at once, configured in
  `config/assignment-lifecycle.yaml`. The package's host-wide `maxConcurrent` limit also applies.
- `delegate` returns a run id. `delegate_reply`, `delegate_status` and `delegate_stop` take it as `runId`;
  without it, status and stop cover every run, and guidance is refused while more than one run is active.
- Fan-out (`resumeFanout`) is refused. Call `delegate` once per mode instead.
- Activity is any progress update from the package, any message from the run, or any reply the worker
  sends it. While a question or permission request waits for the worker, the run is not counted as silent.
- After `delegate.inactivity_timeout` (5 minutes) of silence, the worker asks the run
  to stop, waits 10 seconds, then kills its process group and confirms exit. It resumes
  the session once in a fresh process in the same folder and notifies the worker
  without starting a turn.
- No replacement starts when the processes did not exit, the run reported no session, the run was being
  stopped, the session is no longer bound to the assignment, or the run was already resumed once. The run
  then fails, and the worker receives the failure as a turn-starting message.
- A template's `timeout:` remains a separate wall-clock limit on each run.

## Permissions

Runs use the `edit` tier for implementing and research, and `readonly` for planning and review.

- A readonly run never edits files, whatever the worker answers.
- A request that is not pre-approved goes to the worker. Examples are a shell command that the harness
  does not allow, a folder outside the pre-approved list, web access, or a question from the run.
- An unanswered request is denied after 3 minutes, and the run continues with its best judgment.
- Directories a model passes in `addDirs` are pre-approved for the run, wherever they are. Each must be
  an absolute path to an existing folder, or the call is refused before launch. Nobody is asked to confirm them.

Do not rely on a folder's `.claude/` settings to pre-approve commands: Claude Code can ignore
their allow rules until the workspace is trusted in Claude Code itself. The host operator
adds such commands to the user-level Claude Code settings instead, or trusts the workspace
deliberately. `danger` is never used by workers.

## Staged-delivery checklist

On a larger task, the supervising worker runs `battuta-project checklist tick` and `judge` from the delegated runs' summaries and evidence. The delegated-run check did not confirm that a delegated run can write the project's real specs folder, so the worker does not rely on a run to record progress. The commands record the worker's self-declared `--by` role and a UTC time; the role is not verified because all bots share one host account.

The `checklist` commands, including their help, run without `LINEAR_API_TOKEN`. A delegated run was observed to have the token set in its environment; that is under CoS review, and nothing here changes the host token.

If a specs write is refused after a crash, retry after about 10 seconds; if a leftover guard directory is named, stop and report it, and do not delete it yourself. The full stale-lock behaviour and limits are in [stale specs lock](checklist-stale-lock.md).

## Separate manual functional check

With normal worker authentication and a test-only assignment, confirm that the worker runs
an implement delegation, then a separate review delegation in a new session with specific objectives,
and reports from their summaries. Do not use production assignments for this check.
