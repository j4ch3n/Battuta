import type { CaravanConfig } from "./config.ts";
import type { HandlerResult, SiteHandler } from "./handler.ts";
import { matchSite } from "./match.ts";

/**
 * Reads a link with the handler for its site. A refused link rejects before any
 * handler runs, so no request is made for it.
 */
export async function readLink<H extends SiteHandler>(
  rawUrl: string,
  config: CaravanConfig<H>,
): Promise<HandlerResult> {
  const match = matchSite(rawUrl, config);
  if (!match.ok) {
    throw new Error(`Refused link: ${match.reason}`);
  }
  return match.site.handler.read(rawUrl);
}
