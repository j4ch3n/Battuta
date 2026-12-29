/** Options from one site entry, other than hosts and handler. Passed to its handler unchanged. */
export type SiteOptions = Readonly<Record<string, unknown>>;

/** A fetch-compatible function. The base host supplies it; handlers never pick a transport. */
export type CaravanFetch = (input: string | URL | Request, init?: RequestInit) => Promise<Response>;

/** Builds the fetch for one site entry from the hosts that entry lists. Its redirects may reach only those hosts. */
export type SiteFetchFactory = (siteHosts: readonly string[]) => CaravanFetch;

/** What the base host gives each handler factory: its site options and the injected fetch. */
export interface HandlerDeps {
  readonly options: SiteOptions;
  readonly fetch: CaravanFetch;
}

/** Builds the handler for one site from its options and the injected fetch. */
export type HandlerFactory<H> = (deps: HandlerDeps) => H;

export interface HandlerResult {
  readonly title: string;
  readonly text: string;
}

/** Reads one link. Resolves with title and text, or rejects with a clear Error. */
export interface SiteHandler {
  read(link: string): Promise<HandlerResult>;
}
