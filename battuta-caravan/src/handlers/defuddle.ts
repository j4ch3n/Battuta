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

const X_HOSTS = ["x.com", "twitter.com"];
const YOUTUBE_HOSTS = ["youtube.com", "youtu.be"];
const FXTWITTER_HOST = "api.fxtwitter.com";
/** Defuddle's X extractor falls back here when FxTwitter fails. Never allowed. */
const OEMBED_HOST = "publish.twitter.com";

/** What one read saw on the wire, so X success means FxTwitter answered and Defuddle used no oEmbed. */
interface ReadTrace {
  fxtwitterOk: boolean;
  oembedRefused: boolean;
}

/**
 * Reads a page with Defuddle. Every request, the page included, goes through the injected fetch
 * and never the global one. Defuddle is given the injected fetch too, so its own requests use it.
 */
export const createDefuddleHandler: HandlerFactory<SiteHandler> = ({
  options,
  fetch,
}: HandlerDeps) => {
  const transcriptRequired = readRequireOption(options);
  return {
    async read(link) {
      const host = hostOf(link);
      const isX = X_HOSTS.some((listed) => hostCovers(host, listed));
      const isYouTube = YOUTUBE_HOSTS.some((listed) => hostCovers(host, listed));
      const trace: ReadTrace = { fxtwitterOk: false, oembedRefused: false };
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

      if (isX && (!trace.fxtwitterOk || trace.oembedRefused)) {
        throw new Error(`FxTwitter did not return the post text for ${host}`);
      }
      const transcript = transcriptOf(result);
      if ((isYouTube || transcriptRequired) && transcript === "") {
        throw new Error(
          `No transcript is available for this ${isYouTube ? "YouTube video" : "link"}, so no text was read`,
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

function readRequireOption(options: SiteOptions): boolean {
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
 * Wraps the injected fetch. Refuses publish.twitter.com before any request is made, and records
 * whether FxTwitter answered OK.
 */
function guardFetch(inner: CaravanFetch, trace: ReadTrace): CaravanFetch {
  return async (input, init) => {
    const target = hostOfRequest(input);
    if (target === OEMBED_HOST) {
      trace.oembedRefused = true;
      throw new Error(`Refused a request to ${OEMBED_HOST}: the X oEmbed endpoint is not used`);
    }
    const response = await inner(input, init);
    if (target === FXTWITTER_HOST && response.ok) {
      trace.fxtwitterOk = true;
    }
    return response;
  };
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
