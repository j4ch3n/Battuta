import { readdirSync, readFileSync, existsSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parse } from "yaml";

// Returns the YAML text between a leading "---" line and the next "---" line, or null.
function frontmatterOf(text) {
  const lines = text.split(/\r?\n/);
  if (lines[0] !== "---") return null;
  const end = lines.indexOf("---", 1);
  return end === -1 ? null : lines.slice(1, end).join("\n");
}

function problemWith(text) {
  const source = frontmatterOf(text);
  if (source === null) return "missing leading --- frontmatter block";
  let value;
  try {
    value = parse(source);
  } catch (error) {
    return `frontmatter does not parse as YAML: ${error.message.split("\n")[0]}`;
  }
  if (value === null || typeof value !== "object" || Array.isArray(value))
    return "frontmatter is not a YAML mapping";
  if (typeof value.description !== "string" || value.description.trim() === "")
    return "frontmatter description is missing or empty";
  return null;
}

// Checks every skills-hub/<name>/SKILL.md under root and returns the failures as { file, problem }.
export function checkSkillFrontmatter(root) {
  const catalog = join(root, "skills-hub");
  if (!existsSync(catalog))
    return [{ file: "skills-hub", problem: "catalog directory is missing" }];
  const files = readdirSync(catalog, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => join(catalog, entry.name, "SKILL.md"))
    .filter((path) => existsSync(path))
    .sort();
  if (files.length === 0) return [{ file: "skills-hub", problem: "no SKILL.md files found" }];
  return files.flatMap((path) => {
    const problem = problemWith(readFileSync(path, "utf8"));
    return problem ? [{ file: relative(root, path), problem }] : [];
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  const root = process.cwd();
  const failures = checkSkillFrontmatter(root);
  for (const { file, problem } of failures) console.error(`${file}: ${problem}`);
  if (failures.length > 0) process.exit(1);
  console.log("Skill frontmatter OK");
}
