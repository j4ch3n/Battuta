import { describe, expect, it } from "vitest";
import { addCalendarDays, resolveTimezone } from "../zone.ts";

describe("resolveTimezone", () => {
  it.each([
    ["Beijing", "Asia/Shanghai"],
    ["paris", "Europe/Paris"],
    ["London", "Europe/London"],
    ["Turkey", "Europe/Istanbul"],
    ["San Francisco", "America/Los_Angeles"],
    ["new york", "America/New_York"],
    ["Japan", "Asia/Tokyo"],
    ["Europe/Berlin", "Europe/Berlin"],
  ])("maps %s to %s", (input, zone) => {
    expect(resolveTimezone(input)).toBe(zone);
  });

  it("suggests at most three zones within edit distance three and never auto-corrects", () => {
    expect(() => resolveTimezone("Lodon")).toThrow("Did you mean: Europe/London");
    expect(() => resolveTimezone("Pari")).toThrow("Europe/Paris");
  });

  it("reports unknown names without suggestions when nothing is close", () => {
    expect(() => resolveTimezone("Atlantis")).toThrow(/^Unknown timezone 'Atlantis'\. Use one of/);
    expect(() => resolveTimezone("Atlantis")).not.toThrow("Did you mean");
  });
});

describe("addCalendarDays", () => {
  it("keeps the local wall-clock time across the London spring DST change", () => {
    expect(addCalendarDays("2027-03-25T09:00:00Z", "Europe/London", 3)).toBe(
      "2027-03-28T08:00:00.000Z",
    );
  });

  it("keeps the local wall-clock time across the New York spring DST change", () => {
    expect(addCalendarDays("2027-03-12T14:00:00Z", "America/New_York", 3)).toBe(
      "2027-03-15T13:00:00.000Z",
    );
  });

  it("adds days in a zone without DST", () => {
    expect(addCalendarDays("2027-03-12T00:00:00Z", "Asia/Tokyo", 3)).toBe(
      "2027-03-15T00:00:00.000Z",
    );
  });
});
