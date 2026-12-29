import assert from "node:assert/strict";
import { test } from "node:test";
import { REDACTED, createRedactor } from "../src/redact.ts";
import { FAKE_PASS, FAKE_USER } from "./stub-proxy.ts";

const redact = createRedactor([new URL(`http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:3128`)]);

test("the proxy credentials are removed from any message that carries them", () => {
  const messages = [
    `Could not fetch x.com through the proxy: http://${FAKE_USER}:${FAKE_PASS}@127.0.0.1:3128 refused`,
    `password ${FAKE_PASS} rejected for ${FAKE_USER}`,
    `encoded: ${encodeURIComponent(FAKE_PASS)}`,
  ];
  for (const message of messages) {
    const cleaned = redact(message);
    assert.doesNotMatch(cleaned, /FAKEPASS/);
    assert.ok(cleaned.includes(REDACTED));
  }
});

test("percent-encoded credentials are redacted in their encoded and decoded forms", () => {
  const encoded = createRedactor([new URL("http://a%40b:p%40ss-FAKEPASS@127.0.0.1:3128")]);

  const cleaned = encoded("auth a@b:p@ss-FAKEPASS and a%40b:p%40ss-FAKEPASS");

  assert.doesNotMatch(cleaned, /FAKEPASS|p@ss|p%40ss/);
});

test("a message without credentials, or a proxy URL without any, is left as it is", () => {
  const plain = createRedactor([new URL("http://127.0.0.1:3128")]);

  assert.equal(plain("Could not fetch news.test"), "Could not fetch news.test");
  assert.equal(
    redact("Refused link: scheme ftp is not http"),
    "Refused link: scheme ftp is not http",
  );
});
