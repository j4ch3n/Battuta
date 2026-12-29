# Bot setup manifests

Each role owns one `bots/<profile>/bot.toml`. Source setup and release assembly
read the same declarations through `scripts/bot_setup`; releases retain the TOML.
Pi consumes the prepared settings/resources, not the manifest itself.

## Sections

| Section          | Responsibility                                                                                  |
| ---------------- | ----------------------------------------------------------------------------------------------- |
| `[bot]`          | Role, environment-variable prefix, and `mcp` server ids generated into the bot's `.pi/mcp.json` |
| `[skills]`       | Ordered `include` selection from the runtime skill catalog                                      |
| `[packages]`     | Pinned Pi package sources and repository-relative Node projects to install                      |
| `[[extensions]]` | Named repository-owned extension entry points                                                   |
| `[[files]]`      | File preparation operations with explicit ownership policy                                      |
| `[setup]`        | Ordered, known Python setup steps, restricted by role                                           |
| `[runtime]`      | Private `pi_coding_agent_dir`, relative to the fixed private base                               |
| `[harness]`      | Catalog skills and `mcp` server ids shared with each delegated harness (workers only)           |
| `[defaults]`     | Pi model (`provider/model-id`) and initial thinking preference                                  |

Node dependency versions remain in `package.json` and lockfiles. Secrets stay in
environment files and private state, never TOML. Browser/MCP configuration and
worker resource ownership retain their specialised validation and merge rules.

The root pnpm workspace owns source dependency resolution and its root lockfile.
Dependencies between local packages use `workspace:*` and named package exports.
The individual package lockfiles are retained separately for standalone release
installations; update and verify them when changing a package's dependencies.
Release builds bundle local workspace imports and omit those bundled dependencies
from the installed package manifests.

## Extension discovery and generated settings

Each profile declares its extensions in TOML:

```toml
[[extensions]]
name = "assignment-worker"
source = "assignment-worker/index.ts"
```

Names are unique lowercase kebab-case. Sources are `.ts` or `.js` repository-relative entry
points inside an owning package directory with its own `package.json` and
`pnpm-lock.yaml`; absolute paths and upward traversal are rejected.

Source setup creates relative links under `bots/<profile>/.pi/extensions/`.
Release assembly uses the same selection to build JavaScript packages in that
directory, including their manifests, lockfiles, and required resources.
Release runtime installation installs each package's locked production
dependencies. No raw extension source or development symlinks ship.

Pi discovers these project-local extensions directly. Neither generated settings
nor launch arguments register them again. MCP and codemode use Pi's built-in
extensions rather than paths into `node_modules`. Third-party Pi packages remain
declared in `[packages].pi` and installed through Pi. A package also listed in
`[packages].pi_library` is installed but written to settings without loading its own
extension, so a repository extension can import and wrap it.

Setup generates each profile's `.pi/settings.json` from its manifest and role
defaults. These files and development extension links are Git-ignored, not
maintained inputs. Re-running setup regenerates profile settings; put personal
preferences in private runtime settings instead. Setup tracks its own extension
links, removes deselected links only while unchanged, and refuses to overwrite
custom extension files or links.

## Worker types

Each worker type has its own profile, `bots/worker-<type>/`: `coder`, `researcher`
and `influencer`. `BATTUTA_WORKER_1_TYPE=coder` selects worker-1 and its type in
the environment file; add numbered entries for other instances. Indices are positive
ASCII integers without leading zeroes; gaps are allowed, and no entries means no
workers. There is no count or separate instance map.

Each worker claims only assignments whose `worker_type` matches its own type; see
[assignment runtime](assignments.md). Unknown types stop launch, and the error
lists the available types. Launchers pass the type to the worker as
`BATTUTA_WORKER_TYPE`; changing it requires restarting the worker. Models do not
choose or change a worker's type.

## Private runtime settings

The base is hardcoded once as `~/.battuta/pi-bots`, expanded using the login user's
home. For example:

```toml
[runtime]
pi_coding_agent_dir = "cos-bot/.pi"

[defaults]
model = "claude-directsdk/claude-haiku-5-5"
thinking = "medium"
```

Launchers export the resolved absolute directory as `PI_CODING_AGENT_DIR`, and
`<PI_CODING_AGENT_DIR>/antigravity-acp` as `PI_AGY_HOME` for bots that install `pi-agy-acp`.
Paths must stay below the base, include an instance-home directory, end in `.pi`,
and have no symlinked ancestors. Worker paths must contain `{instance}`, for
example `{instance}/.pi`, resolved independently for `worker-1`, `worker-2`, etc.
Other template substitutions are rejected. Source worker `--bot-dir` must match
that resolved private home.

Setup and launch create private `settings.json` **only when absent**, before
browser or worker preparation. The file receives `defaultThinkingLevel`, is published atomically without
replacement, and has mode `0600`.

An existing file, including `{}`, is not reformatted or backfilled by the
defaults helper. Invalid JSON, non-regular files and symlinks fail rather than
being repaired. Changing TOML does not update existing preferences; change them
in Pi or edit the private settings explicitly. Other owned setup operations,
such as maintaining private browser settings, still preserve preferences while
updating their own fields. The model is not stored in settings: every launch passes `--model` from the manifest's
`[defaults] model` (`provider/model-id`), so the manifest is the single source of truth.
A value that is not `provider/model-id` fails manifest validation. Thinking is not forced.

Current initial defaults:

| Role    | Model                               | Thinking |
| ------- | ----------------------------------- | -------- |
| CoS     | `claude-directsdk/opus`             | low      |
| Manager | `claude-directsdk/haiku`            | medium   |
| Worker  | `claude-directsdk/claude-haiku-5-5` | medium   |

The `claude-directsdk` provider comes from the pinned `pi-claude-directsdk` plugin.

Setup does not authenticate, check provider model availability or invoke a model;
confirm each manifest model matches the operator's account.

## Shared worker settings

Worker profiles share `bots/worker-base/base.toml`. A type's manifest names it with
`extends = "../worker-base/base.toml"` and lists only its differences:

- profile values replace base values; tables merge key by key;
- profile lists add to base lists, and an entry in both is an error;
- a base cannot extend another manifest, and only a file named `base.toml` can be
  extended.

The base's concatenate rule joins three sources in order: `bots/AGENTS_shared.md`,
`bots/AGENTS_worker.md` (shared worker rules for every type), then the type's own
`AGENTS_worker.md`. Releases ship `base.toml` beside each worker's
`bot.toml`, so every bundled worker stays relocatable.

Setup steps declare behaviour that profile names imply: `browser` prepares
and checks the research browser, and `android` checks for a ready phone with `adb`
before launch.

### Source worker preparation

The source launcher copies missing settings and web-search files, rebasing their
resource paths to the selected checkout profile. It does not copy MCP files:
`mcp.json` and `harness-mcp.json` are generated when the private instance is
configured. Authentication, models, and sessions are never copied, and private
instructions are not required. Explicit instance configuration preserves private
preferences/custom resources; extension code, dependencies, and skills remain
shared with the checkout. Releases instead use compiled profile resources and
separate private agent directories.

## Browser settings

The extension's [shared loader](https://cdn.jsdelivr.net/npm/@amaster.ai/pi-shared@0.1.41/dist/settings.js)
merges global < private agent < trusted project settings. It supports
`PI_CODING_AGENT_DIR` but offers no switch to disable global reads. Environment
references expand only in private settings, not trusted project settings.
Consequently project settings contain only shared defaults, never
`${CHROME_PATH}`: a project value would override the expanded private value.

Battuta sets private profile/connection values and shared project defaults.
Optional unset keys can inherit global values; malformed global JSON can prevent
loading. Setup never edits the owner's global file, substitutes HOME, wraps the
loader, or patches the extension. Existing unrelated private preferences are
preserved; conflicting browser values fail rather than being overwritten.

## Web fetch settings

Every bot that installs pi-web-access reads `.pi/web-search.json` from its private
home. Each profile seeds the same settings: a desktop Safari `fetchContent.userAgent`,
YouTube built-in handling off at the top level (`youtube.enabled` false), a top-level
`fetchRouting.providers` list of only `http` and the `caravan` reader, and a top-level
`customFetchProviders.caravan` entry that posts links to Battuta Caravan on loopback
(`127.0.0.1:8909/read`). pi-web-access ignores `youtube`, `fetchRouting` and
`customFetchProviders` when they are nested under `fetchContent`, so only `userAgent`
stays there. The Caravan proxy value is not part of this file; it lives in
`~/.battuta/.env.caravan`.

Setup creates a missing file from the profile and never replaces an existing one.
When an existing file's Battuta-owned keys differ from the profile, setup reports
the keys and leaves the file unchanged.

Battuta owns exactly these keys: `fetchContent.userAgent`, `youtube.enabled`,
`fetchRouting.providers`, `fetchRouting.allowRemoteHostedProviders`, and
`customFetchProviders.caravan`. The update command
`battuta-bot-setup update-web-config --root DIR --env-file FILE` compares the live
file of CoS, Manager and every worker instance selected by the environment file
with its profile. It prints each owned key whose value differs, with its before
and after values, and writes nothing without `--apply`. With `--apply`, it writes
only after every file has been planned, so one invalid file leaves all files
unchanged. Every other setting, including the owner's own `fetchContent` keys, is
kept. The command never creates a missing live file; configure that instance
instead. Running bots keep their current settings until restarted, and restarts
need owner approval.

## File rules

```toml
[[files]]
operation = "concatenate"
sources = [
  { root = "repository", path = "bots/AGENTS_shared.md" },
  { root = "profile", path = "AGENTS_dedicated.md" },
]
target = "AGENTS.md"
destination = "profile"
policy = "replace"
```

- `copy` requires one source; `concatenate` joins text sources with a newline.
- Source roots are `repository` or `profile`. Destinations are `profile` or
  `private` (the private instance home containing `.pi`).
- `replace` refreshes a generated file atomically. `create-only` preserves an
  existing regular file, including custom bytes.
- `merge` (JSON `copy` only) creates the target from a template when missing and
  otherwise adds only top-level template keys that are absent. Existing keys are
  never overwritten. Invalid JSON fails before any write.
- `optional = true` skips a rule if an input is missing. Required private
  templates must be present in the release bundle, or staging fails.
- Release generates each bot's `.pi/mcp.json` from its `[bot] mcp` declarations
  before copying or merging private templates. Servers owned by the catalog are
  replaced on each run; custom entries are kept. Workers also get a generated
  `.pi/harness-mcp.json` from `[harness] mcp`. No profile ships an MCP template.
- Paths are relative, cannot traverse upward, and cannot follow symlinks.
  File operations preflight their selected rules before writing.

### CoS voice replies

Setup gives CoS a Telegram voice reply handler backed by the local studio service
([studio service](studio-service.md)). Explicit voice requests and
`voice.replyMode` produce spoken replies; the default reply mode stays `manual`.
The service speaks Chinese, English or mixed text. If synthesis fails, the reply falls back to
text. Hosts that already define their own Telegram voice handler keep it, so later
setup changes do not replace it.

A generated audio file is not proof of delivery; confirm the voice message in
Telegram separately.

## Setup and validation

Setup steps select known Python functions, not shell commands or imports:
CoS supports Telegram, browser and dream provisioning; Manager supports a GitHub CLI
sign-in check for merging; Worker uses the specialised worker-profile preparation step.
MCP servers are declared by id in `[bot] mcp` (the bot's own `.pi/mcp.json`) and
`[harness] mcp` (delegated harnesses). The global server configuration in
`scripts/bot_setup/src/bot_setup/setup_mcp.toml` defines each server: its URL, roles, exposure, tool
exposure, and any Claude Code timeout.

Use [development commands](commands.md#configuration-verification) for
configuration/launch and contributor checks, and
[skill management](skill-management.md) for selection and staged Git validation.

## Model acceptance

After owner authentication/catalog preparation, separately confirm that CoS and
Manager each answer a short message and complete a harmless tool call with their
manifest models. For DirectSDK, confirm the selected bot answers using its
manifest model. These are owner-approved live functional checks, not installation
validation. Models requiring usage credits can incur separate charges; review
the plugin's usage-credit guard.
