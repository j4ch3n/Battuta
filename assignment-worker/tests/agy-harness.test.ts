import { expect, test, vi } from "vitest";
import { agyHarness, type Harness } from "../agy-harness.ts";

// A package-local stand-in for pi-harness-delegate's devin harness: only its ACP parsing is reused.
const devin = {
  name: "devin",
  displayName: "Devin",
  binary: "devin",
  detect: vi.fn(),
  buildArgs: vi.fn(() => ["acp"]),
  parseLine: vi.fn(),
  extractResult: vi.fn(),
} satisfies Harness;

test.each([
  [
    { model: "gemini-4-neon", addDirs: ["/a", "/b"] },
    ["acp", "--model", "gemini-4-neon", "--add-dir", "/a", "--add-dir", "/b"],
  ],
  [{ addDirs: [] }, ["acp"]],
  [{}, ["acp"]],
])("buildArgs(%o) is %o", (opts, args) => {
  expect(agyHarness(devin).buildArgs(opts)).toEqual(args);
});

test("agy is an ACP harness that parses as devin does", () => {
  const agy = agyHarness(devin);
  expect(agy).toMatchObject({
    name: "agy",
    binary: "agy",
    transport: "acp",
    supportsTransports: ["acp"],
  });
  expect(agy.parseLine).toBe(devin.parseLine);
  expect(agy.extractResult).toBe(devin.extractResult);
});

test("readonly runs in plan, edit in accept-edits, and only those are safe native modes", () => {
  const agy = agyHarness(devin);
  const map = { readonly: ["plan"], edit: ["accept-edits"], danger: ["auto"] };
  expect(agy.permissionMap).toEqual(map);
  expect(agy.acpPermissionMap).toEqual(map);
  expect(agy.safeNativePermissions).toEqual(["plan", "accept-edits"]);
  expect(agy.readonlyNativePermissions).toEqual(["plan"]);
});
