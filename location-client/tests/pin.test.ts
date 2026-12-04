import { describe, expect, it, vi } from "vitest";
import { createPinHandler, createPinStore, handlePinUpdate } from "../pin.ts";

const OWNER = "42";
const pinUpdate = (overrides: Record<string, unknown> = {}) => ({
  update_id: 1,
  message: {
    message_id: 9,
    chat: { id: 42, type: "private" },
    from: { id: 42 },
    location: { latitude: 55.95, longitude: -3.19 },
    ...overrides,
  },
});

describe("handlePinUpdate", () => {
  it.each([
    ["owner's private pin", pinUpdate(), OWNER, "consume"],
    ["another user's pin", pinUpdate({ from: { id: 7 } }), OWNER, "pass"],
    ["a group chat pin", pinUpdate({ chat: { id: -1, type: "group" } }), OWNER, "pass"],
    [
      "a text message",
      { message: { text: "hi", chat: { id: 42, type: "private" }, from: { id: 42 } } },
      OWNER,
      "pass",
    ],
    ["a live-location edit", { edited_message: pinUpdate().message }, OWNER, "pass"],
    ["no owner configured", pinUpdate(), undefined, "pass"],
  ])("%s -> %s", (_name, update, ownerId, verdict) => {
    expect(
      handlePinUpdate(
        update,
        ownerId,
        createPinStore(() => 0),
      ),
    ).toBe(verdict);
  });
});

describe("pin store", () => {
  const THIRTY_MINUTES = 30 * 60 * 1000;

  it("keeps the pin for 30 minutes and then reports none", () => {
    let now = 0;
    const store = createPinStore(() => now);
    store.set(55.95, -3.19);
    now = THIRTY_MINUTES - 1000;
    expect(store.current()).toEqual({ lat: 55.95, lng: -3.19, age_s: 1799 });
    now = THIRTY_MINUTES + 1000;
    expect(store.current()).toEqual({ status: "none" });
  });

  it("a newer pin replaces the older one", () => {
    const store = createPinStore(() => 0);
    store.set(1, 1);
    store.set(2, 2);
    expect(store.current()).toMatchObject({ lat: 2, lng: 2 });
  });
});

describe("createPinHandler", () => {
  it("acknowledges a consumed pin and passes everything else", async () => {
    const acknowledge = vi.fn(() => Promise.resolve(undefined));
    const handler = createPinHandler(
      OWNER,
      createPinStore(() => 0),
      acknowledge,
    );
    expect(await handler(pinUpdate())).toBe("consume");
    expect(await handler({ message: { text: "hi" } })).toBe("pass");
    expect(acknowledge).toHaveBeenCalledTimes(1);
    expect(acknowledge).toHaveBeenCalledWith();
  });
});
