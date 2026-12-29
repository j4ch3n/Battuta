import type { HandlerFactory, SiteHandler } from "./handler.ts";
import { createDefuddleHandler } from "./handlers/defuddle.ts";

/**
 * Every handler name a config file may use. This is the only place handler
 * names appear; the base host looks names up here and nowhere else.
 */
export function defaultRegistry(): Map<string, HandlerFactory<SiteHandler>> {
  return new Map([["defuddle", createDefuddleHandler]]);
}
