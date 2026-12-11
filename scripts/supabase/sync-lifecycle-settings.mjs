// Validates config/assignment-lifecycle.yaml and prints the SQL that stores it in assignment_settings.
// Usage: node scripts/supabase/sync-lifecycle-settings.mjs [path] > settings.sql
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parse } from "yaml";

const DURATIONS = {
  lease: ["duration"],
  heartbeat: ["interval"],
  expiry: ["check_interval"],
  progress: ["report_after"],
  ask: ["chase_after"],
};
const MESSAGES = [
  "expiry_blocker",
  "manager_expiry_notice",
  "dependents_blocked_notice",
  "progress_request",
  "idle_reminder",
  "no_report_blocker",
  "ask_chase",
];
const EFFORTS = ["low", "medium", "high", "xhigh"];
const DIFFICULTIES = ["easy", "medium", "hard", "hail_mary"];
const HARNESSES = ["claude", "agy"];
const UNITS = { s: 1, m: 60, h: 3600 };

function fail(message) {
  throw new Error(`Invalid lifecycle settings: ${message}`);
}
function object(value, path) {
  if (!value || typeof value !== "object" || Array.isArray(value))
    fail(`${path} must be a mapping`);
  return value;
}
function exactKeys(value, keys, path) {
  for (const key of keys) if (!(key in value)) fail(`${path}${key} is required`);
  for (const key of Object.keys(value))
    if (!keys.includes(key)) fail(`${path}${key} is not allowed`);
}
function seconds(value, path) {
  const match = typeof value === "string" ? /^(\d+)([smh])$/.exec(value) : null;
  if (!match || Number(match[1]) === 0) fail(`${path} must be a positive <n>s|m|h duration`);
  return Number(match[1]) * UNITS[match[2]];
}
function count(value, path) {
  if (!Number.isSafeInteger(value) || value <= 0) fail(`${path} must be a positive whole number`);
  return value;
}

function delegateEffort(value) {
  exactKeys(object(value, "delegate.effort"), DIFFICULTIES, "delegate.effort.");
  for (const key of DIFFICULTIES)
    if (!EFFORTS.includes(value[key])) fail(`delegate.effort.${key} must be ${EFFORTS.join(", ")}`);
  return Object.fromEntries(DIFFICULTIES.map((key) => [key, value[key]]));
}
/** Per worker type, a nonempty map of phase to harness and model; influencer never delegates. */
function delegateModels(value) {
  const models = object(value, "delegate.models");
  const settings = {};
  for (const [role, phases] of Object.entries(models)) {
    if (!["coder", "researcher", "ml"].includes(role))
      fail(`delegate.models.${role} is not allowed`);
    const path = `delegate.models.${role}`;
    if (Object.keys(object(phases, path)).length === 0) fail(`${path} needs at least one phase`);
    settings[role] = {};
    for (const [phase, row] of Object.entries(phases)) {
      exactKeys(object(row, `${path}.${phase}`), ["harness", "model"], `${path}.${phase}.`);
      if (!HARNESSES.includes(row.harness)) fail(`${path}.${phase}.harness must be claude or agy`);
      if (typeof row.model !== "string" || !/^\S+$/.test(row.model))
        fail(`${path}.${phase}.model must be text without whitespace`);
      settings[role][phase] = { harness: row.harness, model: row.model };
    }
  }
  return settings;
}

/** Parses and validates the YAML; returns the stored shape with durations in integer seconds. */
export function loadSettings(text) {
  const value = object(parse(text), "settings");
  exactKeys(value, [...Object.keys(DURATIONS), "delegate", "roles", "messages"], "");
  const settings = {};
  for (const [section, keys] of Object.entries(DURATIONS)) {
    exactKeys(object(value[section], section), keys, `${section}.`);
    settings[section] = Object.fromEntries(
      keys.map((key) => [key, seconds(value[section][key], `${section}.${key}`)]),
    );
  }
  const lease = settings.lease.duration,
    heartbeat = settings.heartbeat.interval,
    check = settings.expiry.check_interval;
  if (heartbeat >= lease) fail("heartbeat.interval must be shorter than lease.duration");
  if (check < 60) fail("expiry.check_interval must be at least 1m");
  // pg_cron runs every n minutes only for whole minutes up to 59.
  if (check % 60 !== 0 || check > 59 * 60)
    fail("expiry.check_interval must be a whole number of minutes up to 59m");
  if (settings.progress.report_after <= check)
    fail("progress.report_after must be longer than expiry.check_interval");

  exactKeys(
    object(value.delegate, "delegate"),
    ["inactivity_timeout", "max_runs", "effort", "models"],
    "delegate.",
  );
  settings.delegate = {
    inactivity_timeout: seconds(value.delegate.inactivity_timeout, "delegate.inactivity_timeout"),
    max_runs: count(value.delegate.max_runs, "delegate.max_runs"),
    effort: delegateEffort(value.delegate.effort),
    models: delegateModels(value.delegate.models),
  };

  exactKeys(object(value.roles, "roles"), ["manager"], "roles.");
  if (
    typeof value.roles.manager !== "string" ||
    !/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(value.roles.manager)
  )
    fail("roles.manager must be a mail role name");
  settings.roles = { manager: value.roles.manager };

  // Message text is configuration: only its shape is checked here.
  exactKeys(object(value.messages, "messages"), MESSAGES, "messages.");
  settings.messages = {};
  for (const name of MESSAGES) {
    const message = object(value.messages[name], `messages.${name}`);
    exactKeys(message, ["objective", "body"], `messages.${name}.`);
    if (typeof message.objective !== "string" || typeof message.body !== "string")
      fail(`messages.${name} objective and body must be text`);
    settings.messages[name] = { objective: message.objective, body: message.body };
  }
  return settings;
}

/** One statement for psql or `supabase db query`; the JSON is a single-quoted SQL literal. */
export function statement(settings) {
  return `select public.assignment_settings_apply('${JSON.stringify(settings).replaceAll("'", "''")}'::jsonb);\n`;
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const path = resolve(
    process.argv[2] ?? resolve(import.meta.dirname, "../../config/assignment-lifecycle.yaml"),
  );
  try {
    process.stdout.write(statement(loadSettings(readFileSync(path, "utf8"))));
  } catch (error) {
    console.error(error instanceof Error ? error.message : error);
    process.exit(1);
  }
}
