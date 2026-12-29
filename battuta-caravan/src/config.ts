import { readFileSync } from "node:fs";
import { parse } from "yaml";
import type { HandlerFactory, SiteFetchFactory, SiteOptions } from "./handler.ts";
import { isBareHost } from "./match.ts";

export interface SiteConfig<H> {
  readonly hosts: readonly string[];
  readonly handlerName: string;
  readonly handler: H;
  readonly options: SiteOptions;
}

export interface CaravanConfig<H> {
  readonly sites: readonly SiteConfig<H>[];
}

export class CaravanConfigError extends Error {}

const SITE_ENTRY_KEYS: readonly string[] = ["hosts", "handler", "require"];

export function loadCaravanConfig<H>(
  path: string,
  registry: ReadonlyMap<string, HandlerFactory<H>>,
  fetchFor: SiteFetchFactory,
): CaravanConfig<H> {
  let text: string;
  try {
    text = readFileSync(path, "utf8");
  } catch (error) {
    throw new CaravanConfigError(`Cannot read Caravan config "${path}": ${messageOf(error)}`);
  }
  return parseCaravanConfig(text, registry, fetchFor, `Caravan config "${path}"`);
}

export function parseCaravanConfig<H>(
  text: string,
  registry: ReadonlyMap<string, HandlerFactory<H>>,
  fetchFor: SiteFetchFactory,
  source = "Caravan config",
): CaravanConfig<H> {
  let raw: unknown;
  try {
    raw = parse(text);
  } catch (error) {
    throw new CaravanConfigError(`${source} is not valid YAML: ${messageOf(error)}`);
  }
  if (!isRecord(raw) || !Array.isArray(raw.sites) || raw.sites.length === 0) {
    throw new CaravanConfigError(`${source} must have a non-empty "sites" list`);
  }

  const labelByHost = new Map<string, string>();
  const sites = raw.sites.map((entry: unknown, index) => {
    const site = parseSite(entry, index, registry, fetchFor, source);
    const label = siteLabel(index);
    for (const host of site.hosts) {
      const earlier = labelByHost.get(host);
      if (earlier !== undefined && earlier !== label) {
        throw new CaravanConfigError(
          `${source}: host "${host}" is listed in both ${earlier} and ${label}`,
        );
      }
      labelByHost.set(host, label);
    }
    return site;
  });
  return { sites };
}

function parseSite<H>(
  entry: unknown,
  index: number,
  registry: ReadonlyMap<string, HandlerFactory<H>>,
  fetchFor: SiteFetchFactory,
  source: string,
): SiteConfig<H> {
  const label = siteLabel(index);
  if (!isRecord(entry)) {
    throw new CaravanConfigError(
      `${source}: ${label} must be a mapping with "hosts" and "handler"`,
    );
  }
  const { hosts: rawHosts, handler: handlerName, ...options } = entry;
  if (!Array.isArray(rawHosts) || rawHosts.length === 0) {
    throw new CaravanConfigError(`${source}: ${label} needs "hosts" as a non-empty list`);
  }
  const hosts = rawHosts.map((host: unknown) => {
    const normalized = typeof host === "string" ? host.trim().toLowerCase() : "";
    if (!isBareHost(normalized)) {
      throw new CaravanConfigError(
        `${source}: ${label} has invalid host ${JSON.stringify(host)}; list bare host names such as example.com`,
      );
    }
    return normalized;
  });

  const described = `${label} (hosts: ${hosts.join(", ")})`;
  const unknownKeys = Object.keys(entry).filter((key) => !SITE_ENTRY_KEYS.includes(key));
  if (unknownKeys.length > 0) {
    throw new CaravanConfigError(
      `${source}: ${described} has unknown key ${unknownKeys.map((key) => JSON.stringify(key)).join(", ")}; allowed keys are ${SITE_ENTRY_KEYS.join(", ")}`,
    );
  }
  if (typeof handlerName !== "string" || handlerName === "") {
    throw new CaravanConfigError(`${source}: ${described} needs a "handler" name`);
  }
  const factory = registry.get(handlerName);
  if (factory === undefined) {
    const known = [...registry.keys()].sort().join(", ") || "none";
    throw new CaravanConfigError(
      `${source}: ${described} uses unknown handler "${handlerName}". Registered handlers: ${known}`,
    );
  }
  let handler: H;
  try {
    handler = factory({ options, fetch: fetchFor(hosts) });
  } catch (error) {
    throw new CaravanConfigError(
      `${source}: handler "${handlerName}" for ${described} rejected its options: ${messageOf(error)}`,
    );
  }
  return { hosts, handlerName, handler, options };
}

function siteLabel(index: number): string {
  return `site ${index + 1}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
