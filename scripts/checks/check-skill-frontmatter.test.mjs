import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { after, describe, it } from "node:test";
import { checkSkillFrontmatter } from "./check-skill-frontmatter.mjs";

const scriptPath = resolve(import.meta.dirname, "check-skill-frontmatter.mjs");
const roots = [];

function catalogWith(skillText, name = "broken") {
  const root = mkdtempSync(join(tmpdir(), "battuta-skill-frontmatter-"));
  roots.push(root);
  mkdirSync(join(root, "skills-hub", name), { recursive: true });
  writeFileSync(join(root, "skills-hub", name, "SKILL.md"), skillText);
  return root;
}

after(() => roots.forEach((root) => rmSync(root, { recursive: true, force: true })));

describe("skill frontmatter check", () => {
  const badSkills = {
    "unquoted colon-space in description":
      "---\nname: broken\ndescription: Use when a task: needs one thing\n---\n\n# Broken\n",
    "unclosed quote": "---\nname: broken\ndescription: 'unclosed\n---\n\n# Broken\n",
    "frontmatter is a list": "---\n- not\n- a mapping\n---\n\n# Broken\n",
    "empty description": '---\nname: broken\ndescription: "  "\n---\n\n# Broken\n',
    "missing description": "---\nname: broken\n---\n\n# Broken\n",
    "no frontmatter block": "# Broken\n",
  };
  for (const [label, skillText] of Object.entries(badSkills)) {
    it(`reports ${label}`, () => {
      const failures = checkSkillFrontmatter(catalogWith(skillText));

      assert.deepEqual(
        failures.map((failure) => failure.file),
        ["skills-hub/broken/SKILL.md"],
      );
    });
  }

  it("passes a quoted description", () => {
    const root = catalogWith('---\nname: broken\ndescription: "Use when: fine"\n---\n\n# Broken\n');

    assert.deepEqual(checkSkillFrontmatter(root), []);
  });

  it("exits non-zero and names the file from the command line", () => {
    const root = catalogWith("---\nname: broken\ndescription: Use when: broken\n---\n");

    const result = spawnSync(process.execPath, [scriptPath], { cwd: root, encoding: "utf8" });

    assert.notEqual(result.status, 0);
    assert.match(result.stderr, /skills-hub\/broken\/SKILL\.md:/);
  });
});
