import { generateKeyPairSync, sign } from "node:crypto";

/** A test-only origin identity: a self-signed certificate and its key, PEM encoded. */
export interface TestOrigin {
  readonly cert: string;
  readonly key: string;
}

/**
 * Makes a self-signed certificate for one or more hostnames, in memory, with node:crypto alone.
 * Nothing is written to disk and no binary runs. Only the tests use it: the stub proxy terminates
 * TLS with it inside a CONNECT tunnel, and the test passes the same certificate as the test-only
 * `testOnlyCa` option. Production code never receives it. The first name is the common name.
 */
export function makeTestOrigin(hostnames: string | readonly string[]): TestOrigin {
  const names = typeof hostnames === "string" ? [hostnames] : [...hostnames];
  const [commonName = ""] = names;
  const { publicKey, privateKey } = generateKeyPairSync("ec", { namedCurve: "P-256" });
  const now = Date.now();
  const tbs = seq(
    der(0xa0, der(0x02, Buffer.from([2]))), // version 3
    der(0x02, Buffer.from([1])), // serial number
    seq(oid("1.2.840.10045.4.3.2")), // ecdsa-with-SHA256
    name(commonName), // issuer: self-signed
    seq(generalizedTime(now - DAY_MS), generalizedTime(now + 10 * 365 * DAY_MS)),
    name(commonName), // subject
    publicKey.export({ type: "spki", format: "der" }), // already a DER SEQUENCE
    der(0xa3, seq(subjectAltName(names), basicConstraintsCa())),
  );
  const signature = sign("sha256", tbs, { key: privateKey, dsaEncoding: "der" });
  const certificate = seq(
    tbs,
    seq(oid("1.2.840.10045.4.3.2")),
    der(0x03, Buffer.concat([Buffer.from([0]), signature])),
  );
  return {
    cert: pem("CERTIFICATE", certificate),
    key: privateKey.export({ type: "pkcs8", format: "pem" }).toString(),
  };
}

const DAY_MS = 24 * 60 * 60 * 1000;

function subjectAltName(hostnames: readonly string[]): Buffer {
  return seq(
    oid("2.5.29.17"),
    der(0x04, seq(...hostnames.map((hostname) => der(0x82, Buffer.from(hostname))))),
  );
}

function basicConstraintsCa(): Buffer {
  return seq(
    oid("2.5.29.19"),
    der(0x01, Buffer.from([0xff])), // critical
    der(0x04, seq(der(0x01, Buffer.from([0xff])))), // cA TRUE
  );
}

function name(commonName: string): Buffer {
  return seq(set(seq(oid("2.5.4.3"), der(0x0c, Buffer.from(commonName)))));
}

function generalizedTime(ms: number): Buffer {
  const text = new Date(ms)
    .toISOString()
    .replace(/\.\d{3}Z$/, "Z")
    .replace(/[-:T]/g, "");
  return der(0x18, Buffer.from(text));
}

function oid(dotted: string): Buffer {
  const [first = 0, second = 0, ...rest] = dotted.split(".").map(Number);
  const bytes = [40 * first + second];
  for (const part of rest) {
    const groups = [part & 0x7f];
    for (let value = part >>> 7; value > 0; value >>>= 7) {
      groups.unshift((value & 0x7f) | 0x80);
    }
    bytes.push(...groups);
  }
  return der(0x06, Buffer.from(bytes));
}

function seq(...parts: Buffer[]): Buffer {
  return der(0x30, Buffer.concat(parts));
}

function set(...parts: Buffer[]): Buffer {
  return der(0x31, Buffer.concat(parts));
}

/** One DER element: tag, definite length, content. */
function der(tag: number, content: Buffer): Buffer {
  return Buffer.concat([Buffer.from([tag]), lengthBytes(content.length), content]);
}

function lengthBytes(length: number): Buffer {
  if (length < 0x80) {
    return Buffer.from([length]);
  }
  const bytes: number[] = [];
  for (let value = length; value > 0; value >>>= 8) {
    bytes.unshift(value & 0xff);
  }
  return Buffer.from([0x80 | bytes.length, ...bytes]);
}

function pem(label: string, body: Buffer): string {
  const lines = body.toString("base64").match(/.{1,64}/g) ?? [];
  return `-----BEGIN ${label}-----\n${lines.join("\n")}\n-----END ${label}-----\n`;
}
