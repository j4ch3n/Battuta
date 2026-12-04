import { describe, expect, it, vi } from "vitest";
import { createPinHandler, createPinStore, parsePin } from "../pin.ts";

const OWNER = "42";
const pinUpdate = (overrides: Record<string, unknown> = {}) => ({
  update_id: 1,
  message: {
    message_id: 9,
    chat: { id: 42, type: "private" },
    from: { id: 42 },
    location: { latitude: 51.508, longitude: -0.1247 },
    ...overrides,
  },
});

describe("parsePin", () => {
  it.each([
    ["owner's private pin", pinUpdate(), OWNER, true],
    ["another user's pin", pinUpdate({ from: { id: 7 } }), OWNER, false],
    ["a group chat pin", pinUpdate({ chat: { id: -1, type: "group" } }), OWNER, false],
    [
      "a text message",
      { message: { text: "hi", chat: { id: 42, type: "private" }, from: { id: 42 } } },
      OWNER,
      false,
    ],
    ["a live-location edit", { edited_message: pinUpdate().message }, OWNER, false],
    ["no owner configured", pinUpdate(), undefined, false],
  ])("%s is taken: %s", (_name, update, ownerId, taken) => {
    expect(parsePin(update, ownerId) !== undefined).toBe(taken);
  });

  it("returns the coordinates of the owner's pin", () => {
    expect(parsePin(pinUpdate(), OWNER)).toEqual({ lat: 51.508, lng: -0.1247 });
  });
});

describe("pin store", () => {
  it("keeps the latest pin until a newer one replaces it", () => {
    const store = createPinStore();
    expect(store.current()).toBeUndefined();
    store.set({ lat: 1, lng: 1 });
    store.set({ lat: 2, lng: 2 });
    expect(store.current()).toEqual({ lat: 2, lng: 2 });
  });
});

describe("createPinHandler", () => {
  it("passes the owner's pin to the note and consumes it; other updates pass", async () => {
    const onPin = vi.fn(() => Promise.resolve(undefined));
    const handler = createPinHandler(OWNER, onPin);
    expect(await handler(pinUpdate())).toBe("consume");
    expect(await handler({ message: { text: "hi" } })).toBe("pass");
    expect(onPin).toHaveBeenCalledTimes(1);
    expect(onPin).toHaveBeenCalledWith({ lat: 51.508, lng: -0.1247 });
  });
});
