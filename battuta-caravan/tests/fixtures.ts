import type {
  CaravanFetch,
  HandlerFactory,
  SiteFetchFactory,
  SiteOptions,
} from "../src/handler.ts";

export interface DummyHandler {
  readonly kind: string;
  readonly options: SiteOptions;
}

function dummy(kind: string): HandlerFactory<DummyHandler> {
  return ({ options }) => ({ kind, options });
}

/** Stub fetch for tests: any call fails, so no test reaches the network. */
export const stubFetch: CaravanFetch = async () => {
  throw new Error("stub fetch: no network in unit tests");
};

/** The per-site fetch factory for tests that do not care which site asks. */
export const stubFetchFor: SiteFetchFactory = () => stubFetch;

/** Test-local registry: two dummy handlers, no real site data. */
export function dummyRegistry(): Map<string, HandlerFactory<DummyHandler>> {
  return new Map([
    ["alpha-handler", dummy("alpha-handler")],
    ["beta-handler", dummy("beta-handler")],
  ]);
}

export const TEST_CONFIG = `
sites:
  - hosts: [Alpha.Test, beta.test]
    handler: alpha-handler
  - hosts: [video.test, clips.test]
    handler: beta-handler
    require: transcript
`;
