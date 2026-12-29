import { test } from "node:test";
import assert from "node:assert/strict";

import {
  list,
  read,
  remove,
  upload,
} from "../../src/battuta_artifacts/starters/storage/src/client/files.ts";

// Replaces the global fetch for one call; the real network is never used.
async function withFetch(fake, run) {
  const original = globalThis.fetch;
  globalThis.fetch = fake;
  try {
    return await run();
  } finally {
    globalThis.fetch = original;
  }
}

test("list sends prefix, limit and cursor after the files slash and returns the paged result", async () => {
  const seen = [];
  const page = {
    files: [{ key: "a/b.txt", size: 3, uploaded: "2026-01-01T00:00:00.000Z" }],
    truncated: true,
    cursor: "next",
  };
  const result = await withFetch(
    async (url) => {
      seen.push(url);
      return new Response(JSON.stringify(page), {
        headers: { "content-type": "application/json" },
      });
    },
    () => list({ prefix: "a/", limit: 5, cursor: "c1" }),
  );

  assert.equal(seen[0], "/files/?prefix=a%2F&limit=5&cursor=c1");
  assert.deepEqual(result, page);
});

test("upload reports a 413 as too large, not saved, even when its body cannot be read", async () => {
  const unreadable = { status: 413, json: async () => Promise.reject(new Error("stream broke")) };
  await withFetch(
    async () => unreadable,
    async () => {
      await assert.rejects(upload("big.bin", "data", "application/octet-stream"), (error) => {
        assert.match(error.message, /too large, not saved/);
        return true;
      });
    },
  );
});

test("upload with a 201 whose JSON reply cannot be read still resolves", async () => {
  await withFetch(
    async () => new Response("not json", { status: 201 }),
    async () => {
      assert.deepEqual(await upload("a.txt", "data", "text/plain"), { notice: undefined });
    },
  );
});

test("upload whose connection drops reports that it could not confirm the save", async () => {
  await withFetch(
    async () => {
      throw new TypeError("fetch failed");
    },
    async () => {
      await assert.rejects(upload("a.txt", "data", "text/plain"), (error) => {
        assert.match(error.message, /could not confirm it was saved/);
        assert.doesNotMatch(error.message, /not saved/);
        return true;
      });
    },
  );
});

test("remove and upload reject a dot-segment key without calling fetch", async () => {
  const calls = [];
  await withFetch(
    async (url) => {
      calls.push(url);
      return new Response(null, { status: 204 });
    },
    async () => {
      await assert.rejects(remove("a/../b.txt"), /invalid file key/);
      await assert.rejects(upload("a/../b.txt", "x", "text/plain"), /invalid file key/);
    },
  );
  assert.deepEqual(calls, []);
});

test("read, remove and upload reject an empty key without calling fetch", async () => {
  const calls = [];
  await withFetch(
    async (url) => {
      calls.push(url);
      return new Response(null, { status: 204 });
    },
    async () => {
      await assert.rejects(read(""), /invalid file key/);
      await assert.rejects(remove(""), /invalid file key/);
      await assert.rejects(upload("", "x", "text/plain"), /invalid file key/);
    },
  );
  assert.deepEqual(calls, []);
});

test("read, remove and upload reject a key with an empty segment without calling fetch", async () => {
  const calls = [];
  await withFetch(
    async (url) => {
      calls.push(url);
      return new Response(null, { status: 204 });
    },
    async () => {
      for (const key of ["a/", "/a", "a//b"]) {
        await assert.rejects(read(key), /invalid file key/);
        await assert.rejects(remove(key), /invalid file key/);
        await assert.rejects(upload(key, "x", "text/plain"), /invalid file key/);
      }
    },
  );
  assert.deepEqual(calls, []);
});

test("upload with a 200 response rejects instead of resolving as saved", async () => {
  await withFetch(
    async () => new Response("{}", { status: 200 }),
    async () => {
      await assert.rejects(upload("a.txt", "data", "text/plain"), (error) => {
        assert.equal(error.message, "Upload of a.txt failed with status 200");
        return true;
      });
    },
  );
});
