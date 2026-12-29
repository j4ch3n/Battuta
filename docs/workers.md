# Persistent assignment workers

`assignment-worker/` is a worker-only Pi extension. Each
worker is an ordinary long-lived interactive Pi CLI instance. A fixed
set of operator-started workers competes for whole assignments; no pool manager,
dispatch queue, result queue, or scheduler daemon is introduced.

## Worker types

Each worker has one focus, chosen by `BATTUTA_WORKER_<N>_TYPE`:

| Type         | Focus                                        | Works through                                              |
| ------------ | -------------------------------------------- | ---------------------------------------------------------- |
| `coder`      | Plans, implements, tests and reviews code    | Delegated harness runs and a research browser              |
| `researcher` | Scopes questions and delivers cited findings | Delegated harness runs and a research browser              |
| `influencer` | Operates a phone for social and mobile work  | A connected Android phone; no delegated runs               |
| `ml`         | Writes ML code and runs it on Colab GPU/TPU  | Delegated harness runs and the `colab-machines` MCP server |

Only the researcher carries the `research` skill, and no worker writes PRDs. The
main release bundles every type; the influencer deployment runs influencer workers
only. See [bot setup](bot-setup.md#worker-types) for selection.

## Responsibilities

- CoS supplies the confirmed project, intended outcome, constraints, and authority.
- Manager frames the outcome, supplies initial guidance and publishes complete
  assignment plans and prerequisites. Assignment delegation is mandatory for
  worker-level research, implementation, artifacts and execution verification,
  through complete assignments for the next useful milestone, adapting later
  assignments to reviewed findings. Manager commissions reviews as assignments.
  It remains available for asynchronous results,
  reviews evidence and unblocks/replans/escalates to CoS. Managerial records and
  ticket/PR administration remain Manager-owned. Unavailable delegation is a
  disclosed blocker, not an inline-execution fallback.
- Workers execute ordered TODOs and report explicit outcomes. Extension code
  owns claim/progress/completion and mandatory Manager mail.
- Manager inspects authoritative state and evidence, integrates results, handles
  blockers/replanning, and reports to CoS. CoS retains owner-facing judgment.

See [assignment runtime](assignments.md) for schema, RPC/tool, dependency, state,
and privilege contracts. Assignment completion is not product acceptance.

## Delegation and models

A worker's own Pi model comes from `[defaults] model` in its type's manifest (`bots/worker-<type>/bot.toml`, falling back to the shared `bots/worker-base/base.toml`)
([bot setup](bot-setup.md)). Each assignment's difficulty (`easy` by default, `medium`,
`hard`, `hail_mary`) selects the run's reasoning effort through `delegate.effort` in
`config/assignment-lifecycle.yaml`; it does not select a model.

Coder and researcher workers delegate hands-on work to headless Claude Code and Antigravity runs
(see [delegation](delegation.md)). The worker decides each run's mode, scope and
objective; the extension resolves the harness and model from `delegate.models` in
`config/assignment-lifecycle.yaml` for the worker's type and mode, and passes the effort for
the assignment's difficulty. Up to `delegate.max_runs` runs can execute in the background at
once, and the worker answers their questions and receives their results as messages while it
keeps handling mail ([delegation](delegation.md#how-runs-execute)). It resumes a
session only when the objective continues, and starts a fresh session for review.

## Native Pi lifecycle

The source launcher uses the selected `bots/worker-<type>` profile as cwd and the manifest-derived private
`.pi` as agentDir, then execs the normal pinned Pi CLI with terminal I/O intact.
There is no custom SDK host. On first launch it creates settings from the shared
profile and manifest defaults, rebasing settings resource paths. It also copies a
missing `web-search.json` from that profile. Each instance's MCP configuration is generated
when it is configured, not copied from the profile. Private auth and instructions are not
prerequisites. A missing instance MCP configuration stops launch with a setup command rather
than synthesizing endpoints.
Optional full setup prepares each selected worker type's profile from its `bot.toml` and copies its
configuration into instances. Instances share extension/dependency/catalog resources.
The profile's manifest selects `assignment-worker/index.ts`; source setup links
it into the profile's `.pi/extensions/`, while release assembly stages a compiled
package there. Instance settings do not register that discovered extension again.
Authentication and runtime state are private, never copied. Pi natively discovers the prepared
skills, packages, extensions, and instructions. Runtime code does not parse the
manifest or implement a custom resource loader.

Explicitly configured instances retain setup-only `battutaWorkerResources` ownership metadata.
Explicit reconfiguration replaces those exact owned paths with the current
installation's paths, preserving unrelated custom resources. Pi does not interpret
that metadata at runtime. CoS/Manager configuration never rewrites worker MCP
exposure; worker assignment mutations remain hidden from model/codemode tools.

Installed releases instead use the selected compiled `bots/worker-<type>` profile as cwd and
`~/.battuta/pi-bots/worker-N/.pi` as agentDir. Build-generated instructions/skills
and installed dependencies stay in the installation; private configuration is
generated separately without resource merges. `BATTUTA_WORKER_<N>_TYPE` selects the
numbered systemd instances. Source and release launchers hold an instance lock
across exec. Foreground maintenance requires the selected service to be stopped;
tmux detach never authorizes starting another process for that identity.

Source launch `--bot-dir` must match the worker manifest's private path.
See [bot setup manifests](bot-setup.md) for the fixed private base, worker
substitution and create-only model/thinking defaults.

Startup creates a fresh idle conversation, never automatically resumes an old
claimed crash session. The one exception is a held TODO: the first board read
looks for an `in_process` assignment this worker claimed with a held TODO, and
binds it in a new conversation without starting the TODO again. This works only
while the lease is live; a longer outage blocks the assignment as usual, and the
TODO keeps `held_for`. An assignment change wakes `/worker-next`, a registered control
command that does not require a model call. Busy/pending contexts do not claim.
One serialized coordinator owns at most one binding and one running TODO.

Before subscribing, the extension validates launcher-provided
`BATTUTA_WORKER_TYPE` and claims only assignments made for that type.
The launcher supplies the configured bot ID (`worker-N`) in `AGENT_ID`, alongside `AGENT_ROLE=worker`; claims record
that name as `claimed_by` for traceability. A missing or invalid name stops startup
rather than inventing an ID. Bot names must be distinct wherever operators need
to distinguish workers across hosts.
The launcher sets it from the worker's `BATTUTA_WORKER_<N>_TYPE` selection;
see [worker types](bot-setup.md#worker-types).
Each fresh Pi runtime reloads the same configuration without a model turn.
A missing or unknown type stops startup before network access.
The assignment change stream and reconnects drive matching and claiming in code;
there is no polling timer. No registration tool or model declaration exists. The first execution
turn follows a confirmed claim, prepared workspace and persisted TODO start.
Configuration changes require a restart; restored claims still require the full
configured subset.

After claiming and safely preparing the local scratch workspace, `newSession`
starts a fresh conversation at the same cwd/agentDir.
Setup records the binding before the new extension restores it. Disposal stops
the coordinator and its change-stream connection. A failed/cancelled handoff
blocks the assignment with its explanation and mails Manager.
TODOs within an assignment retain one
conversation; unrelated or reactivated assignments get a fresh one.

The extension persists TODO start before dispatching a normal Pi message with
turn triggering. Pi owns execution, provider retries, errors, and terminal
interaction; the extension adds no awaitable sender bridge or prompt-failure
supervisor. A failure before a turn starts may leave the claim/TODO unfinished
for manual inspection. Message delivery is not execution success. The model's strict
`report_execution_result` tool has no identity/token fields and accepts completed,
blocked or held, nonblank summary, real evidence references, and a required blocker
for blocked and held. A report is recorded in the tool call: a completed report
dispatches the next TODO as a follow-up message or finishes the assignment; a
blocked report blocks it and mails Manager. Reports for a TODO that is no longer
executing are refused.

A held report keeps the TODO `in_progress` and stores what is awaited in its
`held_for`. The worker keeps the claim and the lease. An idle agent gets no reminder
and no block unless Manager mail has arrived since the hold; each such mail earns one
reminder on the next idle without a report. A held TODO is never blocked for going
idle. A completed or blocked report ends the hold. Holding sends no mail; the worker
asks through `ask_manager`.

The coordinator reacts to events, never to a turn ending. An agent run that ends
in a provider error or abort blocks the TODO with the described error (a retry
that recovers clears it). An idle agent with no report gets one reminder, then
the TODO is blocked; an active delegate run, pending messages or an unanswered
Manager question defer both. `ask_manager` sends Manager a question with
`requirements` and chases it every `ask.chase_after` until any Manager mail
arrives. While bound, a heartbeat renews the lease every `heartbeat.interval`; a
refused renewal stops the delegate run, aborts the agent and drops the binding.
When a block cannot be confirmed, the worker drops the binding and lets the lease
lapse, so the database blocks the assignment and tells Manager. See
[assignments](assignments.md#lease-lifecycle).

Approved work tools and assignment inspection/notes are available. Memory context
arrives through the commission; workers do not connect to memory MCP.
Claim/status/control mutations are excluded from model tool
registration, including native MCP/codemode discovery. Workers keep
`send_agent_message` and `reply_agent_message` (Manager-only routing, see
[agent mail](agent-mail.md)); `delegate` is active where its package is installed and runs in the assignment project's code folder by default, or in an explicit `cwd` the supervising worker sends (see [delegation](delegation.md)). Shell and the backend
secret still make this a trusted process, **not a security sandbox**. No Telegram,
worker inbox, nested assignment creation, owner-profile preload, or memory capture runs.
The worker's custom types load no assignment lifecycle extension. The worker retains
responsibility for integration and its execution report. Prompt boundaries are
not sandbox guarantees.

## Project targets and shared files

Workers discover ready assignments across projects and claim each using its
explicit project and assignment ID. Project-context commands also require an
explicit project target; there is no global current-project configuration.
The runtime does not switch cwd or provision a project checkout. It creates only
missing `~/.battuta/projects/<project>/work/<assignment-id>/note.md` scratch paths,
without changing existing note bytes. It verifies the live claim before preparation,
and prepares once per session binding, including a fresh restoration, not before
each TODO or note edit. Workspace paths have a trusted single writer. Unsafe paths or creation
failures become claim-bound blockers; an unconfirmed blocker retains the claim
and pauses. Preparation does not register a project, create `project.yaml` or a
summary, clone code, restore essential inputs, or synchronize files.
Commission only approved work with accessible project inputs; a discovered
mismatch or missing context is a blocker, not an automatic unclaim.
The executing worker checks essential inputs in the commission; directory
readiness alone is not evidence those inputs exist. Note-only work needs no
registered project when its supplied inputs are sufficient.

Concurrent workers may share project files. Manager must choose non-conflicting
boundaries or dependencies. No locking or file synchronization is added; missing
local input must be reported honestly rather than assumed to exist elsewhere.
The bound execution message includes the resolved local workspace paths.
Shared note tools return full local paths resolved for the calling bot;
absolute paths stored in metadata must never be used as local write targets. Persist complete
handoff content in TODO results; local notes alone are not cross-host evidence.

## Notification and manual operations

After confirmed done/blocked persistence, the extension sends one chat from
the worker's bot name to the `manager` mailbox, using the assignment conversation UUID. Mail contains
bounded outcomes/evidence and points to the full authoritative ledger. Its sole
automatic completion check verifies done plus a nonempty terminal TODO set;
it does not claim independent implementation or product verification.

Local Pi custom entries retain binding, accepted-report, handoff, and mail
intent/receipt diagnostics. Known failure, ambiguous acknowledgement, or a lost
local receipt is surfaced without blind retry, durable outbox, or automatic
restart resend. Execution remains done/blocked if mail fails; Manager can inspect
the board when a notification is missing. Never rerun completed work to resend mail.

When Manager cancels an assignment a worker is running, the change stream stops
the worker at once: its delegated runs and agent turn stop, and it mails Manager
a cancelled report listing the unfinished TODOs.

For blocked work, Manager may cancel/replace the assignment or cancel unfinished
TODOs, append revised steps, and reactivate explicitly. Keep completed evidence.
Reactivation invalidates the old claim; cancelled prerequisites never unlock
dependents and terminal work cannot reopen.

A crashed or unreachable worker stops renewing; once its lease lapses the
lifecycle scan blocks the assignment and mails Manager, who replans through the
normal blocked-work workflow. Do not start another worker as an implicit
takeover. Unconfirmed writes or mail require inspection, not automatic retry.
Exiting Pi stops the heartbeat and cleans up timers/connections without
releasing the claim. Age-based reclaim and a dynamic pool remain out of scope.

## Manual acceptance

The human commissions an explicitly approved assignment and observes the normal
Pi UI and Manager result. This is runtime acceptance, not an agent-run setup
test. Stopping/restarting Pi does not release an unfinished assignment claim.
Inspect the authoritative assignment before deciding how to recover; do not
automatically resume/reclaim it or treat a model turn as verified completion.
