import { test } from "node:test";
import assert from "node:assert/strict";

import { canAccessFile } from "../../src/battuta_artifacts/starters/storage/src/server/access.ts";
import {
  SOFT_LIMIT_BYTES,
  handleFiles as serve,
} from "../../src/battuta_artifacts/starters/storage/src/server/files.ts";

const allowAll = () => true;
// The existing tests exercise the handler with an access rule that allows; the access tests at the end pass their own.
const handleFiles = (request, bucket, key, access = allowAll, visibility) =>
  serve(request, bucket, key, access, visibility);

const URL_BASE = "https://private.example.test/artifacts/a/notes/files/";

// A mocked R2 binding: it records what the handler gives it and can be made to refuse.
function fakeBucket({ putError, putResult = {}, objects = {}, deleteError } = {}) {
  const calls = { put: [], delete: [] };
  return {
    calls,
    async put(key, value, options) {
      calls.put.push({ key, value, options });
      if (putError) throw putError;
      return putResult;
    },
    async get(key) {
      return objects[key] ?? null;
    },
    async list(options) {
      calls.list = options;
      return {
        objects: Object.entries(objects).map(([key, o]) => ({
          key,
          size: o.size,
          uploaded: new Date(0),
        })),
        truncated: true,
        cursor: "next",
      };
    },
    async delete(key) {
      calls.delete.push(key);
      if (deleteError) throw deleteError;
    },
  };
}

function upload(headers = {}, { method = "PUT", body = "hello", path = "a.txt" } = {}) {
  return new Request(URL_BASE + path, { method, headers, body, duplex: "half" });
}

const sameOrigin = { "sec-fetch-site": "same-origin" };

test("put streams the body to R2 and reports it saved", async () => {
  const bucket = fakeBucket();
  const response = await handleFiles(
    upload({ ...sameOrigin, "content-length": "5", "content-type": "text/plain" }),
    bucket,
    "a.txt",
  );

  assert.equal(response.status, 201);
  assert.deepEqual(await response.json(), { saved: true, key: "a.txt", size: 5 });
  assert.ok(bucket.calls.put[0].value instanceof ReadableStream, "the stream, not a buffer");
  assert.equal(bucket.calls.put[0].options.httpMetadata.contentType, "text/plain");
});

test("put never reads the body itself", async () => {
  const request = upload({ ...sameOrigin, "content-length": "5" });
  for (const reader of ["formData", "arrayBuffer", "text", "blob", "json"]) {
    request[reader] = () => assert.fail(`request.${reader}() would buffer the file`);
  }

  assert.equal((await handleFiles(request, fakeBucket(), "a.txt")).status, 201);
});

for (const length of [undefined, "", "abc", "-1"]) {
  test(`put without a usable Content-Length (${JSON.stringify(length)}) is a clear error and stores nothing`, async () => {
    const bucket = fakeBucket();
    const headers = length === undefined ? sameOrigin : { ...sameOrigin, "content-length": length };
    const response = await handleFiles(upload(headers), bucket, "a.txt");

    assert.equal(response.status, 411);
    const body = await response.json();
    assert.equal(body.saved, false);
    assert.match(body.error, /Content-Length/);
    assert.equal(bucket.calls.put.length, 0);
  });
}

test("a big upload is never stopped: it is stored and carries a notice", async () => {
  const bucket = fakeBucket();
  const size = SOFT_LIMIT_BYTES + 1;
  const response = await handleFiles(
    upload({ ...sameOrigin, "content-length": String(size) }, { path: "big.bin" }),
    bucket,
    "big.bin",
  );

  assert.equal(response.status, 201);
  const body = await response.json();
  assert.equal(body.saved, true);
  assert.match(body.notice, /25 MB/);
  assert.equal(bucket.calls.put.length, 1);
});

test("a 26 MB upload is streamed to R2 chunk by chunk, never buffered or rejected", async () => {
  const chunkBytes = 1024 * 1024;
  const chunks = 26;
  const size = chunkBytes * chunks;
  assert.ok(size > SOFT_LIMIT_BYTES);
  let produced = 0;
  const body = new ReadableStream(
    {
      pull(controller) {
        if (produced === chunks) return controller.close();
        produced += 1;
        controller.enqueue(new Uint8Array(chunkBytes)); // Made on demand: the whole file never exists at once.
      },
    },
    { highWaterMark: 0 },
  );
  const request = new Request(URL_BASE + "big.bin", {
    method: "PUT",
    headers: { ...sameOrigin, "content-length": String(size) },
    body,
    duplex: "half",
  });
  for (const reader of ["formData", "arrayBuffer", "text", "blob", "json"]) {
    request[reader] = () => assert.fail(`request.${reader}() would buffer the file`);
  }
  const seen = { bytes: 0, chunks: 0, producedWhenFirstChunkRead: undefined };
  const bucket = fakeBucket();
  bucket.put = async (key, value, options) => {
    bucket.calls.put.push({ key, value, options });
    const reader = value.getReader();
    for (;;) {
      const { done, value: chunk } = await reader.read();
      if (done) break;
      seen.producedWhenFirstChunkRead ??= produced;
      seen.bytes += chunk.byteLength;
      seen.chunks += 1;
    }
    return {};
  };

  const response = await handleFiles(request, bucket, "big.bin");

  assert.equal(response.status, 201);
  const reply = await response.json();
  assert.equal(reply.saved, true);
  assert.equal(reply.size, size);
  assert.match(reply.notice, /25 MB/);
  assert.equal(bucket.calls.put.length, 1);
  assert.ok(bucket.calls.put[0].value instanceof ReadableStream, "the stream, not a buffer");
  assert.equal(seen.bytes, size);
  assert.equal(seen.chunks, chunks);
  assert.equal(
    seen.producedWhenFirstChunkRead,
    1,
    "chunks are pulled one at a time, not all read up front",
  );
});

test("an upload, list, read and delete round trip works against one bucket", async () => {
  const store = new Map();
  const bucket = {
    async put(key, value, options) {
      const parts = [];
      for await (const part of value) parts.push(part);
      store.set(key, { body: Buffer.concat(parts), httpMetadata: options.httpMetadata });
      return {};
    },
    async get(key) {
      const kept = store.get(key);
      return kept
        ? {
            size: kept.body.length,
            httpEtag: '"e"',
            body: kept.body,
            httpMetadata: kept.httpMetadata,
          }
        : null;
    },
    async list() {
      return {
        objects: [...store].map(([key, o]) => ({
          key,
          size: o.body.length,
          uploaded: new Date(0),
        })),
        truncated: false,
      };
    },
    async delete(key) {
      store.delete(key);
    },
  };
  const send = (request, key) => handleFiles(request, bucket, key);

  assert.equal(
    (
      await send(
        upload({ ...sameOrigin, "content-length": "5", "content-type": "text/plain" }),
        "a.txt",
      )
    ).status,
    201,
  );
  assert.deepEqual(
    (await (await send(new Request(URL_BASE), "")).json()).files.map((f) => [f.key, f.size]),
    [["a.txt", 5]],
  );
  assert.equal(await (await send(new Request(URL_BASE + "a.txt"), "a.txt")).text(), "hello");
  assert.equal(
    (await send(upload(sameOrigin, { method: "DELETE", body: undefined }), "a.txt")).status,
    200,
  );
  assert.equal((await send(new Request(URL_BASE + "a.txt"), "a.txt")).status, 404);
  assert.deepEqual((await (await send(new Request(URL_BASE), "")).json()).files, []);
});

test("each app's file API touches only the bucket it is given", async () => {
  const mine = fakeBucket({
    objects: { "a.txt": { size: 1, httpEtag: '"m"', body: "mine", httpMetadata: {} } },
  });
  const theirs = fakeBucket({
    objects: { "a.txt": { size: 1, httpEtag: '"t"', body: "theirs", httpMetadata: {} } },
  });

  await handleFiles(
    upload({ ...sameOrigin, "content-length": "5" }, { path: "new.txt" }),
    mine,
    "new.txt",
  );
  await handleFiles(upload(sameOrigin, { method: "DELETE", body: undefined }), mine, "a.txt");
  await handleFiles(new Request(URL_BASE + "?limit=5"), mine, "");

  assert.equal(mine.calls.put.length + mine.calls.delete.length, 2);
  assert.deepEqual([theirs.calls.put, theirs.calls.delete, theirs.calls.list], [[], [], undefined]);
  assert.equal(
    await (await handleFiles(new Request(URL_BASE + "a.txt"), theirs, "a.txt")).text(),
    "theirs",
  );
});

test("a file at the soft limit has no notice", async () => {
  const response = await handleFiles(
    upload({ ...sameOrigin, "content-length": String(SOFT_LIMIT_BYTES) }),
    fakeBucket(),
    "k",
  );

  assert.equal((await response.json()).notice, undefined);
});

const refusals = [
  [
    "a 413 from R2",
    Object.assign(
      new Error("put: Your proposed upload exceeds the maximum allowed object size. (10011)"),
      { status: 413 },
    ),
    413,
  ],
  ["a binding error without a status", new Error("put: Internal Error (10001)"), 502],
  ["a non-error throw", "boom", 502],
];
for (const [label, error, status] of refusals) {
  test(`put reports ${label} as an error, never as saved`, async () => {
    const response = await handleFiles(
      upload({ ...sameOrigin, "content-length": "5" }),
      fakeBucket({ putError: error }),
      "a.txt",
    );

    assert.equal(response.status, status);
    const body = await response.json();
    assert.equal(body.saved, false);
    assert.equal(body.deleted, undefined);
    assert.match(body.error, /upload failed/);
  });
}

test("put reports a null result from R2 as not saved", async () => {
  const response = await handleFiles(
    upload({ ...sameOrigin, "content-length": "5" }),
    fakeBucket({ putResult: null }),
    "a.txt",
  );

  assert.equal(response.status, 502);
  assert.equal((await response.json()).saved, false);
});

const crossSiteCases = [
  ["Sec-Fetch-Site cross-site", { "sec-fetch-site": "cross-site" }],
  ["Sec-Fetch-Site same-site", { "sec-fetch-site": "same-site" }],
  ["Sec-Fetch-Site none", { "sec-fetch-site": "none" }],
  ["a foreign Origin without Sec-Fetch-Site", { origin: "https://evil.example" }],
  [
    "a foreign Origin and a cross-site Sec-Fetch-Site",
    { origin: "https://evil.example", "sec-fetch-site": "cross-site" },
  ],
  [
    "a matching Origin but Sec-Fetch-Site cross-site",
    { origin: "https://private.example.test", "sec-fetch-site": "cross-site" },
  ],
  ["no Sec-Fetch-Site and no Origin (no headers)", {}],
];
for (const [label, headers] of crossSiteCases) {
  for (const method of ["PUT", "DELETE"]) {
    test(`${method} with ${label} is refused and changes nothing`, async () => {
      const bucket = fakeBucket();
      const request = upload(
        { ...headers, "content-length": "5" },
        { method, body: method === "PUT" ? "hello" : undefined },
      );
      const response = await handleFiles(request, bucket, "a.txt");

      assert.equal(response.status, 403);
      assert.equal(bucket.calls.put.length + bucket.calls.delete.length, 0);
    });
  }
}

const sameSiteCases = [
  ["Sec-Fetch-Site same-origin", { "sec-fetch-site": "same-origin" }],
  ["a matching Origin and no Sec-Fetch-Site", { origin: "https://private.example.test" }],
];
for (const [label, headers] of sameSiteCases) {
  test(`PUT and DELETE with ${label} are allowed`, async () => {
    const bucket = fakeBucket();
    const put = await handleFiles(upload({ ...headers, "content-length": "5" }), bucket, "a.txt");
    const del = await handleFiles(
      upload(headers, { method: "DELETE", body: undefined }),
      bucket,
      "a.txt",
    );

    assert.equal(put.status, 201);
    assert.equal(del.status, 200);
    assert.deepEqual(bucket.calls.delete, ["a.txt"]);
  });
}

test("a cross-site GET is not blocked (it only reads)", async () => {
  const objects = {
    "a.txt": { size: 1, httpEtag: '"x"', body: "x", httpMetadata: { contentType: "text/plain" } },
  };
  const request = new Request(URL_BASE + "a.txt", { headers: { "sec-fetch-site": "cross-site" } });

  assert.equal((await handleFiles(request, fakeBucket({ objects }), "a.txt")).status, 200);
});

test("delete reports an R2 refusal as an error, not as deleted", async () => {
  const error = Object.assign(new Error("delete: denied (10000)"), { status: 403 });
  const response = await handleFiles(
    upload(sameOrigin, { method: "DELETE", body: undefined }),
    fakeBucket({ deleteError: error }),
    "a.txt",
  );

  assert.equal(response.status, 403);
  const body = await response.json();
  assert.equal(body.deleted, undefined);
  assert.match(body.error, /delete failed/);
});

test("get returns the file as a sandboxed, non-sniffed download", async () => {
  const objects = {
    "a.txt": { size: 3, httpEtag: '"e"', body: "abc", httpMetadata: { contentType: "text/html" } },
  };
  const response = await handleFiles(
    new Request(URL_BASE + "a.txt"),
    fakeBucket({ objects }),
    "a.txt",
  );

  assert.equal(response.status, 200);
  assert.equal(await response.text(), "abc");
  assert.equal(response.headers.get("content-type"), "text/html");
  assert.equal(response.headers.get("content-security-policy"), "sandbox");
  assert.equal(response.headers.get("x-content-type-options"), "nosniff");
});

test("get of a missing key is 404", async () => {
  assert.equal((await handleFiles(new Request(URL_BASE + "no"), fakeBucket(), "no")).status, 404);
});

test("list returns keys with a cursor and clamps the limit", async () => {
  const objects = { "a.txt": { size: 1 }, "b/c.txt": { size: 2 } };
  const bucket = fakeBucket({ objects });
  const response = await handleFiles(
    new Request(URL_BASE + "?prefix=b/&limit=99999&cursor=c1"),
    bucket,
    "",
  );

  assert.deepEqual(await response.json(), {
    files: [
      { key: "a.txt", size: 1, uploaded: "1970-01-01T00:00:00.000Z" },
      { key: "b/c.txt", size: 2, uploaded: "1970-01-01T00:00:00.000Z" },
    ],
    truncated: true,
    cursor: "next",
  });
  assert.deepEqual(bucket.calls.list, { limit: 1000, prefix: "b/", cursor: "c1" });
});

// The list is at files/?query. files?query is refused on the original URL, before the bucket; the bare and slash forms list.
const BARE_LIST = "https://private.example.test/artifacts/a/notes/files";

test("a list as files?prefix= is refused with a clear error naming files/?, and the bucket is not listed", async () => {
  const bucket = fakeBucket();
  const response = await handleFiles(new Request(BARE_LIST + "?prefix=b/"), bucket, "");

  assert.equal(response.status, 400);
  assert.match((await response.json()).error, /files\/\?/);
  assert.equal(bucket.calls.list, undefined);
});

test("a bare files list with no query still lists", async () => {
  const bucket = fakeBucket({ objects: { "a.txt": { size: 1 } } });
  const response = await handleFiles(new Request(BARE_LIST), bucket, "");

  assert.equal(response.status, 200);
  assert.equal((await response.json()).files[0].key, "a.txt");
  assert.deepEqual(bucket.calls.list, { limit: 100, prefix: undefined, cursor: undefined });
});

test("files/ lists with and without a query", async () => {
  const plain = fakeBucket();
  assert.equal((await handleFiles(new Request(BARE_LIST + "/"), plain, "")).status, 200);
  assert.deepEqual(plain.calls.list, { limit: 100, prefix: undefined, cursor: undefined });

  const queried = fakeBucket();
  assert.equal(
    (await handleFiles(new Request(BARE_LIST + "/?prefix=b/"), queried, "")).status,
    200,
  );
  assert.equal(queried.calls.list.prefix, "b/");
});

for (const key of ["", "../x", "a/../b", "a//b", "a/./b", "a\\b", "a\u0000b", "x".repeat(1025)]) {
  test(`invalid key ${JSON.stringify(key.slice(0, 12))} is refused`, async () => {
    const bucket = fakeBucket();
    const response = await handleFiles(
      upload({ ...sameOrigin, "content-length": "5" }),
      bucket,
      key,
    );

    assert.equal(response.status, 400);
    assert.equal(bucket.calls.put.length, 0);
  });
}

test("other methods are not allowed", async () => {
  const response = await handleFiles(
    new Request(URL_BASE + "a.txt", { method: "POST", body: "x" }),
    fakeBucket(),
    "a.txt",
  );

  assert.equal(response.status, 405);
  assert.equal(response.headers.get("allow"), "GET, PUT, DELETE");
});

// ---- Access rule: the app's own code decides, before the bucket is touched.

const ACTIONS = [
  ["list", () => new Request(URL_BASE + "?prefix=u1/"), ""],
  ["read", () => new Request(URL_BASE + "u1/a.txt"), "u1/a.txt"],
  [
    "write",
    () => upload({ ...sameOrigin, "content-length": "5" }, { path: "u1/a.txt" }),
    "u1/a.txt",
  ],
  [
    "delete",
    () => upload(sameOrigin, { method: "DELETE", body: undefined, path: "u1/a.txt" }),
    "u1/a.txt",
  ],
];
const untouched = (bucket) =>
  bucket.calls.put.length +
  bucket.calls.delete.length +
  (bucket.calls.list ? 1 : 0) +
  (bucket.calls.get ?? 0);

function watchedBucket() {
  const bucket = fakeBucket({ objects: { "u1/a.txt": { size: 1, httpEtag: "e", body: "x" } } });
  const get = bucket.get;
  bucket.calls.get = 0;
  bucket.get = async (key) => {
    bucket.calls.get += 1;
    return get(key);
  };
  return bucket;
}

// The starter's default rule decides from BATTUTA_APP_VISIBILITY, which the route reads from the Worker env and passes in.
// battuta-artifact sets it to "private" for a private app and sets nothing for a public one.
for (const [action, make, key] of ACTIONS) {
  test(`an app without the visibility marker refuses ${action} by default, even with a forged same-origin Origin`, async () => {
    const bucket = watchedBucket();
    const request = make();
    request.headers.set("origin", new URL(request.url).origin);
    request.headers.set("sec-fetch-site", "same-origin");
    const response = await handleFiles(request, bucket, key, canAccessFile, undefined);

    assert.equal(response.status, 403);
    assert.equal(untouched(bucket), 0, "no bucket method was called");
    if (action === "write") assert.equal((await response.json()).saved, false);
  });

  test(`the private marker allows ${action} by default`, async () => {
    const response = await handleFiles(make(), watchedBucket(), key, canAccessFile, "private");
    assert.ok([200, 201].includes(response.status), `status ${response.status}`);
  });

  for (const marker of ["public", "", "Private", "private ", "true"]) {
    test(`the marker ${JSON.stringify(marker)} refuses ${action} by default`, async () => {
      const bucket = watchedBucket();
      const response = await handleFiles(make(), bucket, key, canAccessFile, marker);

      assert.equal(response.status, 403);
      assert.equal(untouched(bucket), 0, "no bucket method was called");
    });
  }
}

test("the default rule allows only the exact value private", () => {
  const allow = (marker) => canAccessFile(new Request(URL_BASE), "read", "a.txt", marker);
  assert.equal(allow("private"), true);
  for (const marker of [undefined, "", "public", "PRIVATE", "private ", "true"]) {
    assert.equal(allow(marker), false, String(marker));
  }
});

test("the marker reaches the rule unchanged, and a write still needs the same-origin check under the default rule", async () => {
  const seen = [];
  const rule = (_request, _action, _target, visibility) => (seen.push(visibility), true);
  await handleFiles(
    new Request(URL_BASE + "u1/a.txt"),
    watchedBucket(),
    "u1/a.txt",
    rule,
    "private",
  );
  assert.deepEqual(seen, ["private"]);

  const bucket = watchedBucket();
  const response = await handleFiles(
    upload({ "sec-fetch-site": "cross-site", "content-length": "5" }),
    bucket,
    "a.txt",
    canAccessFile,
    "private",
  );
  assert.equal(response.status, 403);
  assert.equal(bucket.calls.put.length, 0);
});

test("an allow rule permits only what it names", async () => {
  const onlyRead = (_request, action, target) => action === "read" && target === "u1/a.txt";
  const seen = [];
  for (const [action, make, key] of ACTIONS) {
    const response = await handleFiles(make(), watchedBucket(), key, onlyRead);
    seen.push([action, response.status === 403]);
  }
  assert.deepEqual(seen, [
    ["list", true],
    ["read", false],
    ["write", true],
    ["delete", true],
  ]);
  const other = await handleFiles(
    new Request(URL_BASE + "u1/b.txt"),
    watchedBucket(),
    "u1/b.txt",
    onlyRead,
  );
  assert.equal(other.status, 403);
});

test("the rule gets the action, the key, or the requested prefix for a list, and no body", async () => {
  const calls = [];
  const record = (request, action, target) => (
    calls.push([action, target, request.method, request.body]),
    true
  );
  for (const [, make, key] of ACTIONS) await handleFiles(make(), watchedBucket(), key, record);
  assert.deepEqual(
    calls.map((c) => c.slice(0, 3)),
    [
      ["list", "u1/", "GET"],
      ["read", "u1/a.txt", "GET"],
      ["write", "u1/a.txt", "PUT"],
      ["delete", "u1/a.txt", "DELETE"],
    ],
  );
  assert.ok(calls.every((c) => c[3] === null));
  await handleFiles(new Request(URL_BASE), watchedBucket(), "", record);
  assert.deepEqual(calls.at(-1).slice(0, 2), ["list", ""]);
});

// The documented example: files live under users/<user id>/, and the list is limited to that prefix.
const exampleUser = (request) => request.headers.get("x-test-user");
const exampleRule = (request, action, target) => {
  const user = exampleUser(request);
  if (!user) return false;
  return target.startsWith(`users/${user}/`) && (action !== "list" || target.length > 0);
};

test("with the example rule one user cannot list, read, overwrite or delete another user's files", async () => {
  const objects = { "users/alice/a.txt": { size: 1, httpEtag: "e", body: "x" } };
  const as = (user, request) => (request.headers.set("x-test-user", user), request);
  const bucket = () => fakeBucket({ objects });
  const mine = [
    new Request(URL_BASE + "?prefix=users/alice/"),
    new Request(URL_BASE + "users/alice/a.txt"),
    upload({ ...sameOrigin, "content-length": "5" }, { path: "users/alice/a.txt" }),
    upload(sameOrigin, { method: "DELETE", body: undefined, path: "users/alice/a.txt" }),
  ];
  const keys = ["", "users/alice/a.txt", "users/alice/a.txt", "users/alice/a.txt"];
  for (const [i, request] of mine.entries()) {
    const own = await handleFiles(as("alice", request.clone()), bucket(), keys[i], exampleRule);
    assert.ok(own.status < 300, `alice, request ${i}: ${own.status}`);
    const b = bucket();
    const theirs = await handleFiles(as("bob", request.clone()), b, keys[i], exampleRule);
    assert.equal(theirs.status, 403, `bob, request ${i}`);
    assert.equal(b.calls.put.length + b.calls.delete.length + (b.calls.list ? 1 : 0), 0);
  }
  // Bob cannot list everything, or another user's prefix, or reach a sibling prefix by name.
  for (const query of [
    "",
    "?prefix=",
    "?prefix=users/",
    "?prefix=users/alice",
    "?prefix=users/alic",
  ]) {
    const b = bucket();
    const response = await handleFiles(
      as("bob", new Request(URL_BASE + query)),
      b,
      "",
      exampleRule,
    );
    assert.equal(response.status, 403, query);
    assert.equal(b.calls.list, undefined);
  }
  // A request with no user is refused.
  assert.equal(
    (
      await handleFiles(
        new Request(URL_BASE + "users/alice/a.txt"),
        bucket(),
        "users/alice/a.txt",
        exampleRule,
      )
    ).status,
    403,
  );
});

const badRules = [
  [
    "throws",
    () => {
      throw new Error("session lookup failed");
    },
  ],
  [
    "rejects",
    async () => {
      throw new Error("session lookup failed");
    },
  ],
  ["returns nothing", () => undefined],
  ["returns a promise of nothing", async () => undefined],
  ["returns a truthy non-true value", () => "yes"],
  ["returns null", () => null],
];
for (const [label, rule] of badRules) {
  for (const [action, make, key] of ACTIONS) {
    test(`a rule that ${label} refuses ${action}`, async () => {
      const bucket = watchedBucket();
      const response = await handleFiles(make(), bucket, key, rule);
      assert.equal(response.status, 403);
      assert.equal(untouched(bucket), 0);
    });
  }
}

test("a write still needs the same-origin check when the rule allows it", async () => {
  const bucket = watchedBucket();
  const response = await handleFiles(
    upload({ "sec-fetch-site": "cross-site", "content-length": "5" }),
    bucket,
    "a.txt",
    allowAll,
  );
  assert.equal(response.status, 403);
  assert.equal(bucket.calls.put.length, 0);
});

test("the rule never receives the upload stream", async () => {
  let body = "unset";
  const bucket = fakeBucket();
  const response = await handleFiles(
    upload({ ...sameOrigin, "content-length": "5" }),
    bucket,
    "a.txt",
    (r) => ((body = r.body), true),
  );
  assert.equal(response.status, 201);
  assert.equal(body, null);
  assert.ok(bucket.calls.put[0].value instanceof ReadableStream);
});

// The router drops trailing slashes from the key, so the handler gets `reports` for a request to files/reports/.
// Each refused path must be refused for read, write and delete, before the rule and the bucket.
test("a request path with an empty segment is refused before the rule and the bucket, for read, write and delete", async () => {
  const cases = [
    ["reports/", "reports"],
    ["reports//", "reports"],
    ["/a", "/a"],
    ["a//b", "a//b"],
    ["a/", "a"],
  ];
  for (const [path, key] of cases) {
    for (const method of ["PUT", "GET", "DELETE"]) {
      const bucket = fakeBucket({
        objects: { reports: { size: 5, httpEtag: '"r"', body: "hello", httpMetadata: {} } },
      });
      let asked = 0;
      const rule = () => ((asked += 1), true);
      const headers = method === "PUT" ? { ...sameOrigin, "content-length": "1" } : sameOrigin;
      const request = new Request(URL_BASE + path, {
        method,
        headers,
        body: method === "PUT" ? "x" : undefined,
        duplex: "half",
      });
      const response = await handleFiles(request, bucket, key, rule);
      const label = `${method} ${path}`;
      assert.equal(response.status, 400, label);
      assert.equal((await response.json()).error, "Invalid file key.", label);
      assert.deepEqual([bucket.calls.put, bucket.calls.delete, asked], [[], [], 0], label);
    }
  }
});

test("reports/ leaves an existing reports file unchanged for PUT, GET and DELETE", async () => {
  const objects = { reports: { size: 5, httpEtag: '"r"', body: "hello", httpMetadata: {} } };
  const bucket = fakeBucket({ objects });
  const put = await handleFiles(
    new Request(URL_BASE + "reports/", {
      method: "PUT",
      headers: { ...sameOrigin, "content-length": "1" },
      body: "x",
      duplex: "half",
    }),
    bucket,
    "reports",
  );
  const del = await handleFiles(
    new Request(URL_BASE + "reports/", { method: "DELETE", headers: sameOrigin }),
    bucket,
    "reports",
  );
  const get = await handleFiles(new Request(URL_BASE + "reports/"), bucket, "reports");
  assert.deepEqual([put.status, del.status, get.status], [400, 400, 400]);
  assert.equal(objects.reports.body, "hello");
  assert.deepEqual([bucket.calls.put, bucket.calls.delete], [[], []]);
});

test("an encoded slash is refused, and encoded normal keys address exactly the key requested", async () => {
  const bucket = fakeBucket();
  const encodedSlash = await handleFiles(
    new Request(URL_BASE + "reports%2F", {
      method: "PUT",
      headers: { ...sameOrigin, "content-length": "1" },
      body: "x",
      duplex: "half",
    }),
    bucket,
    "reports/",
  );
  assert.equal(encodedSlash.status, 400);

  const nested = await handleFiles(
    upload({ ...sameOrigin, "content-length": "1" }, { path: "u1/My%20file%C3%A9%2B%25.txt" }),
    bucket,
    "u1/My file\u00e9+%.txt",
  );
  assert.equal(nested.status, 201);
  assert.equal(bucket.calls.put[0].key, "u1/My file\u00e9+%.txt");
});

// A normal key may itself contain "files/": the route's prefix is the last "files/" in the path, not the first.
test("a normal key that contains files/ reads, writes and deletes", async () => {
  const bucket = fakeBucket({
    objects: { "files/a.txt": { size: 5, httpEtag: '"f"', body: "hello", httpMetadata: {} } },
  });
  const put = await handleFiles(
    upload({ ...sameOrigin, "content-length": "5" }, { path: "files/a.txt" }),
    bucket,
    "files/a.txt",
  );
  assert.equal(put.status, 201);
  const get = await handleFiles(new Request(URL_BASE + "files/a.txt"), bucket, "files/a.txt");
  assert.equal(get.status, 200);
  assert.equal(await get.text(), "hello");
  const del = await handleFiles(
    new Request(URL_BASE + "files/a.txt", { method: "DELETE", headers: sameOrigin }),
    bucket,
    "files/a.txt",
  );
  assert.equal(del.status, 200);
  assert.deepEqual(bucket.calls.delete, ["files/a.txt"]);
  assert.equal(bucket.calls.put[0].key, "files/a.txt");
});
