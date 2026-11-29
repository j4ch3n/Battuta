---
name: obsidian-note-taking
description: Use when recording, finding, reading, organising, or indexing owner-facing project findings, conclusions, or meeting records in the project's Obsidian vault folder, or after binding a vault folder to a project.
---

# Obsidian project notes

## Objective

Keep a project's owner-facing record — findings, conclusions, and meeting
records worth the owner's reading time — in the project's bound Obsidian
folder, with every note stating its scope so later readers pick the right file.

## Capabilities and boundaries

The vault is an ordinary folder synced by the host; work only through file
reads and edits. Never run sync, Git, or Obsidian app commands on it.

- **Stay inside the bound folder.** The vault also holds the owner's own notes
  and other material. Read or change only files under the folder that
  `battuta-project obsidian path` returns for the project at hand. One folder
  belongs to one project.
- **Owner record only.** PRDs and specs belong to project-spec tools,
  assignment working material to the `execution-note-taking` skill, and rich
  presentations or live demos to the `artifacts` skill. Research belongs here
  as its conclusions and evidence, not as a search diary.
- Never write credentials or unrelated private data. Do not rewrite the body
  of a note you did not author unless the owner asks.

Use the `obsidian-markdown` skill for Obsidian syntax (wikilinks, callouts,
properties) and the `obsidian-bases` skill for optional `.base` views.

## Commands

`OBSIDIAN_FOLDER` must name the synced vault. Run from any directory and name the
project explicitly; for names beginning with `-`, put `--` before the arguments.

```sh
battuta-project obsidian path <project>               # absolute bound folder
battuta-project obsidian notes <project> [--missing] [--json]
battuta-project obsidian bind <project> <folder>      # vault-relative folder
battuta-project init <project> --obsidian <folder>    # bind while creating
```

- `notes` prints one tab-separated line per file: path, `type`, `updated`,
  `summary`. Markdown without a summary shows `(no summary)`; other files show
  `(attachment)`. Hidden folders such as `.obsidian/` are skipped. `--missing`
  keeps only Markdown notes without a summary. `--json` returns
  `{"folder": ..., "notes": [{"path", "type", "updated", "summary"}]}`.
- `bind` creates a missing folder or adopts an existing one and never moves
  files. Rebinding changes only the configuration. It refuses a folder inside,
  containing, or equal to another project's folder, and hidden or escaping
  paths. Its output reports notes without a summary.
- A nonzero exit means the binding is unusable: an unbound project, a missing
  folder, or unset `OBSIDIAN_FOLDER`. Report it and do not fall back to the
  vault root or another folder.

## Note index

Every maintained note starts with these properties; keep any others the note has:

```yaml
---
summary: Audit-export vendor evaluation — which tiers qualify and why.
type: finding   # finding | conclusion | meeting | reference
updated: 2026-11-29
---
```

`summary` states what belongs in the file, not only what it holds today.

## Record or update a note

1. Run `obsidian notes` and read the candidate notes whose summary covers the
   material.
2. Add to a note only if the material fits its summary. Otherwise create a
   note in a fitting subfolder (for example `findings/` or `meetings/`), with a
   clear file name.
3. Write the frontmatter, update `updated`, and widen `summary` in the same edit
   when the note's scope grows. If the note had no summary, add the index
   properties as part of this edit.
4. When renaming or moving a note, update wikilinks to it within the bound
   folder; file edits do not get Obsidian's automatic link updates.

When the owner asks for a conversation or meeting to be recorded, propose the
destination first — the existing note and section, or the new path — and write
only after the owner confirms. Record decisions, reasons, open questions, and
follow-ups, not a transcript.

## Index existing notes

After a `bind` or `init --obsidian` reports notes without a summary, commission
`manager` to index them through the `communicate-with-manager` skill, naming the
project and the count. This needs no owner involvement.

To index:

1. Run `obsidian notes <project> --missing` and read each listed note.
2. Add only `summary`, `type`, and `updated`. Summarise the note's existing
   scope, use `reference` when no other type fits, and set `updated` to the
   file's last-modified date.
3. Never change the body. Keep existing properties, their order, and values.
   If a note already uses `summary` or `type` for something else, leave it and
   report it.
4. Reply with the indexed paths and summaries so the result can be checked.

## Example

Recording "the Pro tier lacks audit export (pricing page checked 2026-11-29)"
into `findings/vendor-audit-export.md`, whose summary covers vendor audit-export
evaluation, keeps related evidence together. Appending it to
`meetings/2026-11-20.md` because that note was open, or editing the owner's
`Personal/` folder, is wrong. **Why:** the summary is the only index later
readers have, and the owner's own notes are outside the project's boundary.
