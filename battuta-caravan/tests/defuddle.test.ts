import assert from "node:assert/strict";
import { test } from "node:test";
import { parseCaravanConfig } from "../src/config.ts";
import { readLink } from "../src/dispatch.ts";
import type { CaravanFetch, SiteOptions } from "../src/handler.ts";
import { createDefuddleHandler } from "../src/handlers/defuddle.ts";
import { defaultRegistry } from "../src/registry.ts";

interface RecordedReply {
  readonly status?: number;
  readonly type: string;
  readonly body: string;
}

/**
 * Stub for the injected fetch. It answers only the exact URLs it was given, records every request,
 * and answers anything else with 404, so an unexpected request shows up in the assertions. No network.
 */
function recordingFetch(replies: Readonly<Record<string, RecordedReply>>) {
  const requested: string[] = [];
  const fetch: CaravanFetch = async (input) => {
    const href = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    requested.push(href);
    const reply = replies[href];
    return reply
      ? new Response(reply.body, {
          status: reply.status ?? 200,
          headers: { "content-type": reply.type },
        })
      : new Response("not recorded", { status: 404 });
  };
  return { fetch, requested };
}

function handlerWith(fetch: CaravanFetch, options: SiteOptions = {}) {
  return createDefuddleHandler({ options, fetch });
}

const HTML = "text/html; charset=utf-8";
const JSON_TYPE = "application/json";
const TEXT_XML = "text/xml; charset=utf-8";

// The site options the committed config gives its entries: X requires a post, YouTube a transcript.
const TRANSCRIPT_OPTIONS: SiteOptions = { require: "transcript" };
const POST_OPTIONS: SiteOptions = { require: "post" };

// Hand-written X shape: a shell page with no post text, and an FxTwitter reply for one post.
const X_LINK = "https://x.com/example_user/status/1234567890";
const FX_URL = "https://api.fxtwitter.com/example_user/status/1234567890";
const X_SHELL = `<!doctype html><html><head><title>X</title></head><body><noscript>JavaScript is not available.</noscript></body></html>`;
const FX_POST = JSON.stringify({
  code: 200,
  message: "OK",
  tweet: {
    id: "1234567890",
    url: X_LINK,
    text: "Recorded post text for the test.",
    created_at: "Thu Jan 01 00:00:00 +0000 2026",
    author: { name: "Example User", screen_name: "example_user" },
  },
});

// Hand-written YouTube shape: a watch page, with or without caption tracks, and one caption file.
const YOUTUBE_LINKS = [
  "https://www.youtube.com/watch?v=exampleVid01",
  "https://youtu.be/exampleVid01",
];
const CAPTION_URL = "https://www.youtube.com/api/timedtext?v=exampleVid01&lang=en";
const CAPTION_XML = `<?xml version="1.0" encoding="utf-8" ?><transcript><text start="0" dur="2">Recorded transcript line one.</text><text start="2" dur="2">Recorded transcript line two.</text></transcript>`;

function youtubePage(withCaptions: boolean): string {
  const captions = withCaptions
    ? `,"captions":{"playerCaptionsTracklistRenderer":{"captionTracks":[{"baseUrl":"${CAPTION_URL}","languageCode":"en"}]}}`
    : "";
  const player = `{"videoDetails":{"videoId":"exampleVid01","title":"Example video","author":"Example channel","shortDescription":"Recorded description."}${captions}}`;
  return `<!doctype html><html><head><title>Example video</title></head><body><script>var ytInitialPlayerResponse = ${player};</script></body></html>`;
}

function youtubeReplies(link: string, withCaptions: boolean): Record<string, RecordedReply> {
  const replies: Record<string, RecordedReply> = {
    [link]: { type: HTML, body: youtubePage(withCaptions) },
  };
  if (withCaptions) {
    replies[CAPTION_URL] = { type: TEXT_XML, body: CAPTION_XML };
  }
  return replies;
}

function isYouTubeHost(href: string): boolean {
  const host = new URL(href).hostname;
  return host === "youtube.com" || host.endsWith(".youtube.com") || host === "youtu.be";
}

test("a YouTube reply without a transcript is a clear error, not success, empty text or an image link", async () => {
  for (const link of YOUTUBE_LINKS) {
    const { fetch, requested } = recordingFetch(youtubeReplies(link, false));

    await assert.rejects(
      () => handlerWith(fetch, TRANSCRIPT_OPTIONS).read(link),
      /No transcript is available for this link, so no text was read/,
    );
    assert.ok(requested.length > 0);
    assert.ok(requested.every(isYouTubeHost), `only YouTube hosts are requested: ${requested}`);
  }
});

test("a YouTube video with captions returns its transcript as the text", async () => {
  const { fetch } = recordingFetch(youtubeReplies(YOUTUBE_LINKS[0], true));

  const result = await handlerWith(fetch, TRANSCRIPT_OPTIONS).read(YOUTUBE_LINKS[0]);

  assert.equal(result.title, "Example video");
  assert.match(result.text, /Recorded transcript line one\./);
  assert.match(result.text, /Recorded transcript line two\./);
});

test("require: post reads an X post through FxTwitter with useAsync on, and no other host is asked", async () => {
  const { fetch, requested } = recordingFetch({
    [X_LINK]: { type: HTML, body: X_SHELL },
    [FX_URL]: { type: JSON_TYPE, body: FX_POST },
  });

  const result = await handlerWith(fetch, POST_OPTIONS).read(X_LINK);

  assert.match(result.text, /Recorded post text for the test\./);
  assert.deepEqual(requested, [X_LINK, FX_URL]);
});

test("a link on publish.twitter.com is refused by the guard before any request leaves", async () => {
  const link =
    "https://publish.twitter.com/oembed?url=https%3A%2F%2Fx.com%2Fexample_user%2Fstatus%2F1234567890";
  const { fetch, requested } = recordingFetch({});

  await assert.rejects(
    () => handlerWith(fetch).read(link),
    /Refused a request to publish\.twitter\.com/,
  );
  assert.deepEqual(requested, []);
});

test("require: post: when FxTwitter does not answer OK, the X read is a clear error and makes no other request", async () => {
  const failures: Record<string, RecordedReply>[] = [
    { [FX_URL]: { status: 500, type: JSON_TYPE, body: "{}" } },
    {
      [FX_URL]: {
        status: 404,
        type: JSON_TYPE,
        body: JSON.stringify({ code: 404, message: "NOT_FOUND" }),
      },
    },
  ];
  for (const fxReply of failures) {
    const { fetch, requested } = recordingFetch({
      [X_LINK]: { type: HTML, body: X_SHELL },
      ...fxReply,
    });

    await assert.rejects(
      () => handlerWith(fetch, POST_OPTIONS).read(X_LINK),
      /api\.fxtwitter\.com did not return the post text for x\.com/,
    );
    // Defuddle may retry FxTwitter in its second async pass; no other URL is ever requested.
    assert.deepEqual([...new Set(requested)], [X_LINK, FX_URL]);
  }
});

test("require: post: a publish.twitter.com request is refused even when FxTwitter answered OK", async () => {
  // FxTwitter answers 200 with no post text, so Defuddle falls back to its oEmbed request on
  // publish.twitter.com. The guard refuses that request before it leaves, and the read is an error.
  const { fetch, requested } = recordingFetch({
    [X_LINK]: { type: HTML, body: X_SHELL },
    [FX_URL]: { type: JSON_TYPE, body: JSON.stringify({ code: 200, message: "OK" }) },
  });

  await assert.rejects(
    () => handlerWith(fetch, POST_OPTIONS).read(X_LINK),
    /api\.fxtwitter\.com did not return the post text for x\.com/,
  );
  assert.deepEqual([...new Set(requested)], [X_LINK, FX_URL]);
});

test("the injected fetch is the only fetch: the global fetch is never called", async (t) => {
  const globalFetch = t.mock.fn(async () => {
    throw new Error("global fetch must not be used");
  });
  t.mock.property(globalThis, "fetch", globalFetch as unknown as typeof globalThis.fetch);
  const { fetch } = recordingFetch(youtubeReplies(YOUTUBE_LINKS[0], true));

  const result = await handlerWith(fetch, TRANSCRIPT_OPTIONS).read(YOUTUBE_LINKS[0]);

  assert.match(result.text, /Recorded transcript line one\./);
  assert.equal(globalFetch.mock.callCount(), 0);
});

const ARTICLE_LINK = "https://news.example.test/story";
const ARTICLE_PAGE = `<!doctype html><html><head><title>Recorded story</title></head><body><article><h1>Recorded story</h1><p>${"Recorded article sentence. ".repeat(40)}</p></article></body></html>`;

test("a site Defuddle can read needs no handler change: its article text is returned", async () => {
  const { fetch } = recordingFetch({ [ARTICLE_LINK]: { type: HTML, body: ARTICLE_PAGE } });

  const result = await handlerWith(fetch).read(ARTICLE_LINK);

  assert.match(result.text, /Recorded article sentence\./);
});

test("require: transcript on a site with no transcript is a clear error", async () => {
  const { fetch } = recordingFetch({ [ARTICLE_LINK]: { type: HTML, body: ARTICLE_PAGE } });

  await assert.rejects(
    () => handlerWith(fetch, { require: "transcript" }).read(ARTICLE_LINK),
    /No transcript is available for this link, so no text was read/,
  );
});

test("an unsupported require value stops the handler from being built", () => {
  const { fetch } = recordingFetch({});
  for (const require of ["captions", "", "Post", true]) {
    assert.throws(
      () => handlerWith(fetch, { require }),
      /"require" must be "transcript" or "post"/,
    );
  }
});

for (const key of ["kind", "fxtwitter_host", "refuse_hosts", "requre"]) {
  test(`the handler rejects the unknown option ${key} and names it, so the handler is not built`, () => {
    const { fetch } = recordingFetch({});
    assert.throws(
      () => handlerWith(fetch, { [key]: "transcript" }),
      new RegExp(`unknown option "${key}"; allowed options are require`),
    );
  });
}

const REFUSED_LINKS = [
  "https://publish.twitter.com/oembed?url=https%3A%2F%2Fx.com%2Fexample_user%2Fstatus%2F1234567890",
  "https://sub.publish.twitter.com/oembed?url=https%3A%2F%2Fx.com%2Fexample_user%2Fstatus%2F1234567890",
];

test("a subdomain of a refused host is refused by the guard before any request leaves", async () => {
  for (const link of REFUSED_LINKS) {
    const { fetch, requested } = recordingFetch({});

    await assert.rejects(
      () => handlerWith(fetch).read(link),
      /Refused a request to .*publish\.twitter\.com/,
    );
    assert.deepEqual(requested, []);
  }
});

test("a site entry with only hosts and handler reads with no extra rule and no error", async () => {
  for (const link of [X_LINK, "https://twitter.com/example_user/status/1234567890"]) {
    const { fetch, requested } = recordingFetch({
      [link]: { type: HTML, body: X_SHELL },
      [FX_URL]: { type: JSON_TYPE, body: FX_POST },
    });
    const config = parseCaravanConfig(
      "sites:\n  - hosts: [x.com, twitter.com]\n    handler: defuddle\n",
      defaultRegistry(),
      () => fetch,
    );

    const result = await readLink(link, config);

    assert.match(result.text, /Recorded post text for the test\./);
    assert.deepEqual(requested, [link, FX_URL]);
  }
});

test("a site entry with only hosts and handler applies no transcript rule to a YouTube link", async () => {
  const link = YOUTUBE_LINKS[0];
  const { fetch } = recordingFetch(youtubeReplies(link, false));
  const config = parseCaravanConfig(
    "sites:\n  - hosts: [youtube.com, youtu.be]\n    handler: defuddle\n",
    defaultRegistry(),
    () => fetch,
  );

  const result = await readLink(link, config);

  assert.equal(result.title, "Example video");
});
