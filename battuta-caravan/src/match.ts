import type { CaravanConfig, SiteConfig } from "./config.ts";

export interface SiteMatch<H> {
  readonly ok: true;
  readonly site: SiteConfig<H>;
  /** The URL host, lowercased. */
  readonly host: string;
  /** The listed host that matched: the host itself or a parent of it. */
  readonly listedHost: string;
}

export interface SiteRefusal {
  readonly ok: false;
  readonly reason: string;
}

/**
 * Picks the site for a link by its URL host only. A listed host matches itself
 * and its subdomains; a host that only ends with the same letters does not. When several listed
 * hosts match, the longest one wins.
 */
export function matchSite<H>(rawUrl: string, config: CaravanConfig<H>): SiteMatch<H> | SiteRefusal {
  let url: URL;
  try {
    url = new URL(rawUrl);
  } catch {
    return refuse("not an absolute URL");
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") {
    return refuse(`scheme "${url.protocol}" is not http or https`);
  }

  const host = url.hostname.toLowerCase();
  let best: SiteMatch<H> | undefined;
  for (const site of config.sites) {
    for (const listed of site.hosts) {
      if (hostCovers(host, listed) && listed.length > (best?.listedHost.length ?? 0)) {
        best = { ok: true, site, host, listedHost: listed };
      }
    }
  }
  return best ?? refuse(`host "${host}" is not listed`);
}

/** True when a lowercased host is a listed host or one of its subdomains. A host that only ends with the same letters is not. */
export function hostCovers(host: string, listed: string): boolean {
  return host === listed || host.endsWith(`.${listed}`);
}

const HOST_PATTERN = /^[a-z0-9-]+(\.[a-z0-9-]+)*$/;

/** True when a lowercased value is a bare host name such as example.com: no scheme, path or port. */
export function isBareHost(value: string): boolean {
  return HOST_PATTERN.test(value);
}

function refuse(reason: string): SiteRefusal {
  return { ok: false, reason };
}
