# Project configuration and identity

The global Battuta directory is `~/.battuta/`. Projects use only its `projects/`
child; there is no configurable project root or global current-project file.

```text
~/.battuta/projects/
  atlas/
    project.yaml
    SUMMARY.md
    code/
    worktrees/
      <name>/
```

A regular `project.yaml` in an immediate, nonhidden, nonsymlink directory marks a
registered project. The directory name is the exact project identity; its managed
root is that directory and its checkout is always `code/`. Projects initialized without `--github` start with a local git repository in `code/` (`main` with an empty initial commit), and untracked `code/` directories are initialized on demand by `battuta-project` and worker delegation. `battuta-project github link` records `github.repository` and sets `origin` in `code/`. `battuta-project worktree` keeps git worktrees of that checkout under `worktrees/<name>`, on new branches (default `agent/<name>`), outside the checkout, and `worktree merge` integrates verified worktrees via GitHub PR or local merge; workers' plain `git worktree` commands are rewritten to it by the worker extension. YAML does not duplicate
the project name or checkout path.

```yaml
version: 1
github:
  repository: owner/atlas
linear:
  project_id: your-linear-project-id
  team_id: your-linear-team-id
obsidian:
  folder: Projects/Atlas
ads:
  customer_id: 123-456-7890
  login_customer_id: 987-654-3210
```

Associations are optional; omitted GitHub/Linear/Obsidian sections default to null values.
The optional `ads` section holds only two IDs: the Google Ads customer ID and the
optional login (manager) customer ID. Each is written as 10 digits or as
`123-456-7890`, and is stored as 10 digits. Google Ads holds everything else about
the account. Because unknown fields are rejected, the installed `battuta-project`
CLI must be updated before any project is linked with `battuta-project ads link`.
When editing `project.yaml` by hand, quote a 10-digit customer ID (`"1234567890"`);
unquoted, YAML reads it as a number and the strict model refuses it. The CLI writes a string.
`obsidian.folder` is a POSIX path relative to the vault named by `OBSIDIAN_FOLDER`;
`battuta-project obsidian bind` and `init --obsidian` reject hidden or escaping
paths and any folder equal to, inside, or containing another project's folder.
Binding creates a missing folder and never moves notes. `obsidian notes` reads each
Markdown note's leading YAML frontmatter (`summary`, `type`, `updated`) as the
folder index, skipping hidden entries; malformed frontmatter counts as no summary.
Unknown configuration fields and unsupported versions are rejected. CLI discovery
validates registered configurations and checkouts before returning a catalog;
broken projects cause an error, not a partial successful list. Spec tools require
a safe registration marker but remain independent of association contents and
checkout health.

Each project operation names its target explicitly. Initialization does not select
a project. Commands for different projects can run concurrently; association
updates to the same project should be serialized. Missing/unknown targets never
fall back to another conversation or the working directory. Project configuration
uses atomic file replacement; it is not a concurrent-edit merge system.

Assignments/TODOs remain in Supabase, memories in the memory service, and managed
documents in their existing stores. Their project labels are references to
filesystem identity, not duplicate project registration catalogs. Renaming a
directory changes that identity and does not rename those references.
