import type { DefuddleOptions, DefuddleResponse } from "defuddle";
import { Defuddle } from "defuddle/node";
import type {
  CaravanFetch,
  HandlerDeps,
  HandlerFactory,
  HandlerResult,
  SiteHandler,
  SiteOptions,
} from "../handler.ts";
import { hostCovers } from "../match.ts";

/** The type of Defuddle's fetch option. Named through its options so src/ never names the global fetch. */
type DefuddleFetch = NonNullable<DefuddleOptions["fetch"]>;

/** Site options this handler accepts. Any other option in a site entry is rejected at startup. */
const DEFUDDLE_OPTION_KEYS: readonly string[] = ["require"];

const X_HOSTS = ["x.com", "twitter.com"];
const YOUTUBE_HOSTS = ["youtube.com", "youtu.be"];
const FXTWITTER_HOST = "api.fxtwitter.com";
/** Defuddle's X extractor falls back here when FxTwitter fails. Never requested, nor any subdomain of it. */
const REFUSED_HOSTS = ["publish.twitter.com"];

/** What one read saw on the wire, so X success means FxTwitter answered and no refused host was asked. */
interface ReadTrace {
  fxtwitterOk: boolean;
  refused: boolean;
}

/**
 * Reads a page with Defuddle. Every request, the page included, goes through the injected fetch
 * and never the global one. Defuddle is given the injected fetch too, so its own requests use it.
 */
export const createDefuddleHandler: HandlerFactory<SiteHandler> = ({
  options,
  fetch,
}: HandlerDeps) => {
  const transcriptRequired = readOptions(options);
  return {
    async read(link) {
      const host = hostOf(link);
      const isX = coveredBy(host, X_HOSTS);
      const isYouTube = coveredBy(host, YOUTUBE_HOSTS);
      const trace: ReadTrace = { fxtwitterOk: false, refused: false };
      const guarded = guardFetch(fetch, trace);

      const page = await guarded(link, { headers: { Accept: "text/html,application/xhtml+xml" } });
      if (!page.ok) {
        throw new Error(`Could not fetch the page for ${host}: HTTP ${page.status}`);
      }
      const html = await page.text();
      const result = await Defuddle(html, link, {
        useAsync: true,
        separateMarkdown: true,
        fetch: guarded as DefuddleFetch,
      } satisfies DefuddleOptions);

      if (isX && (!trace.fxtwitterOk || trace.refused)) {
        throw new Error(`${FXTWITTER_HOST} did not return the post text for ${host}`);
      }
      const transcript = transcriptOf(result);
      if (transcriptRequired && transcript === "") {
        throw new Error(
          `No transcript is available for this ${isYouTube ? "video" : "link"}, so no text was read`,
        );
      }
      const text = transcript !== "" ? transcript : (result.contentMarkdown ?? "").trim();
      if (text === "") {
        throw new Error(`No readable text was found at this link on ${host}`);
      }
      return resultOf(result, text);
    },
  };
};

/** Checks the site options this handler knows and returns whether a transcript is required. */
function readOptions(options: SiteOptions): boolean {
  const unknownKeys = Object.keys(options).filter((key) => !DEFUDDLE_OPTION_KEYS.includes(key));
  if (unknownKeys.length > 0) {
    throw new Error(
      `unknown option ${unknownKeys.map((key) => JSON.stringify(key)).join(", ")}; allowed options are ${DEFUDDLE_OPTION_KEYS.join(", ")}`,
    );
  }
  if (options.require === undefined) {
    return false;
  }
  if (options.require === "transcript") {
    return true;
  }
  throw new Error(
    `"require" must be "transcript" when set, got ${JSON.stringify(options.require)}`,
  );
}

/**
 * Wraps the injected fetch. Refuses a request to a refused host, or any subdomain of one, before
 * it is made, and records whether FxTwitter answered OK.
 */
function guardFetch(inner: CaravanFetch, trace: ReadTrace): CaravanFetch {
  return async (input, init) => {
    const target = hostOfRequest(input);
    if (coveredBy(target, REFUSED_HOSTS)) {
      trace.refused = true;
      throw new Error(`Refused a request to ${target}: this site never requests that host`);
    }
    const response = await inner(input, init);
    if (target === FXTWITTER_HOST && response.ok) {
      trace.fxtwitterOk = true;
    }
    return response;
  };
}

/** True when the host is one of the listed hosts or a subdomain of one. */
function coveredBy(host: string, listed: readonly string[]): boolean {
  return listed.some((item) => hostCovers(host, item));
}

function transcriptOf(result: DefuddleResponse): string {
  const transcript = result.variables?.transcript;
  return typeof transcript === "string" ? transcript.trim() : "";
}

function resultOf(result: DefuddleResponse, text: string): HandlerResult {
  return { title: result.title.trim(), text };
}

function hostOf(link: string): string {
  try {
    return new URL(link).hostname.toLowerCase();
  } catch {
    throw new Error("Refused a link that is not an absolute URL");
  }
}

function hostOfRequest(input: string | URL | Request): string {
  const href = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  try {
    return new URL(href).hostname.toLowerCase();
  } catch {
    throw new Error("Refused a request with an invalid URL");
  }
}
