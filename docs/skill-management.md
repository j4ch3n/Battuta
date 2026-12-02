# Runtime skill management

## Catalog and selection metadata

`skills-hub/<name>/` owns each complete runtime skill: `SKILL.md`, references,
templates, scripts, assets, and required license notices. Contributor skills
stay in `.agents/skills/`; executable packages such as `project-context-cli/`
stay outside the catalog.

Each profile declares an ordered selection in `bots/<profile>/bot.toml`:

```toml
[skills]
include = ["project-management", "execution-note-taking"]
```

Other sections declare setup and private runtime defaults; see
[bot setup manifests](bot-setup.md). There is no separate skill-selection JSON file.

These selections do not grant tools or permissions. Local source configuration
creates relative `.pi/skills/<name>` links into the catalog for CoS and Manager;
worker setup copies selected files into `.pi/skills/` for Pi discovery and leaves
existing files unchanged. Remove a prepared file before setup to refresh it.
All `.pi/skills/` output is ignored and must never be committed. CoS and Manager
reconfiguration reconciles only owned same-name hub links and refuses to overwrite
custom selected content. Empty selections are valid. Worker selections do not
create or launch workers.

Names must be unique lowercase kebab-case and match catalog directory and
frontmatter names. The shared validator rejects unknown fields, invalid
types/names, duplicates, unknown skills, traversal, escaping links, and missing
or non-regular entry points. There is no inheritance or dependency resolution.

## Validation and releases

The owning implementation is `scripts/bot_setup/`; packaging reuses it.

- `pnpm check:skills` checks all profile manifests against the shared catalog.
- `pnpm precommit` checks staged selections and entry points from the Git index;
  unstaged repairs cannot make invalid staged content pass.
- `battuta-packaging validate-bundle --root ROOT` validates generated role resources
  and selections without a source catalog or network.

Release builds copy complete selected skills, including nested resources and
notices, into each role's `.pi/skills/`. They generate `AGENTS.md` and compile
extensions during the build. The archive contains no `skills-hub/` source
catalog. Releases retain each `bot.toml` for private setup and launch;
`bots/release.json` records the resolved selections. Pi
discovers the installed role's resources natively. Worker instances of one type share
that type's installed profile while retaining separate private state; no discovery links
or skill copies are created in persistent bot homes during release setup.

Source setup validates selections before configuration writes and does not wipe
custom discovery content. When removing generated checkout links, inspect them first;
report unfamiliar local content rather than deleting it or following links
into the catalog.

## Maintaining skills

Every worker type selects `artifacts` through the shared worker base for
commissioned creation and authorized publication. The coder pairs it with
`frontend-design` and `emil-design-eng`, also shared via `[claude] skills` for
delegated Claude Code execution. Only the researcher selects `research`, and no
worker selects `prd`. Manager selects
`artifact-review` for independent editorial judgment and `impeccable` to translate
design languages into UX flow, states, and structured critique. CoS selects
`design-principles` and `impeccable` to set creative direction, feel, visitor mode,
and visual dislikes in briefs to Manager while retaining final owner communication
and intent/authority, not production tooling. The `worker-influencer` profile omits
these aesthetic skills. CoS's dedicated instructions own everyday voice and Telegram
message-form judgment; the Telegram extension's bundled `telegram-bridge` skill owns
bridge syntax and delivery mechanics. Neither location grants transport permissions.

CoS and Manager select `project-management` for the project lifecycle and managed
document operations within their respective authority. Both also select
`obsidian-note-taking` for owner-facing findings, conclusions, and meeting records
in the project's bound vault folder, with the vendored `obsidian-markdown` and
`obsidian-bases` skills for syntax and views; workers do not. Assignment working
notes stay with `execution-note-taking` for Manager and workers. Workers select
`execute-assignment` for commissioned project orientation and verified execution,
not project administration. Selections do not transfer document permissions.

The coder worker profile alone selects the vendored opt-in `ponytail`,
`ponytail-audit`, and `ponytail-debt` skills for minimal-change implementation,
audit, and shortcut-debt reporting, and also shares them via `[claude] skills`
for delegated Claude Code execution. Upstream hooks, plugins, and display-only
skills are not vendored. The code-quality lens of the upstream `ponytail-review`
skill is folded into the worker `review` delegate template
(`bots/worker-coder/.pi/delegate/templates/claude/review.md`), and the skill itself was
removed. Because worker setup is create-only, existing worker homes keep their
old template and skill copies until those prepared files are removed and setup
reruns. The template's code-review rubric is derived from DietrichGebert/ponytail
at commit `ebd8654c2c627f721eb8f9c0d1bd4090a29f9e10`, MIT License.

- Add or edit complete skill sources in the hub, never generated bot output.
- Describe **when to use** a skill through the task or situation, never the
  identity of its invoker. Each `SKILL.md` states its objective, capabilities,
  boundaries, workflow, practical rationale, and a concise positive/negative
  example pair. Reuse an equivalent existing section rather than adding headings
  mechanically.
- Define roles only where they are recipients, authorities, subjects, or evidence
  sources. Loading a skill neither assigns that role nor grants its tools,
  permissions, or publication authority. Preserve literal routes such as
  `manager` and `cos` and state the real authorization prerequisite instead.
- Keep command detail, storage mechanics, and large templates in the skill's
  owned references. Link to the owning technical documentation rather than
  copying implementation details into workflow rationale.
- Rename directory, frontmatter, selections, owned links, callers, and maintained
  references together; do not keep duplicate instruction copies.
- Remove affected selections and callers before removing a source. Never
  discard custom content, private credentials, or session state.

Run manifest checks, affected support/Node checks, formatting, and local-link
validation. Test selection/validation and executable contracts, not prompt
wording. Installation guidance is indexed in
[release setup](../RELEASE.md#extension-and-skill-setup-index).
