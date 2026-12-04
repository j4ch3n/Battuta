/** Telegram location pins for CoS: held in memory for 30 minutes, never logged or saved. */
export const PIN_TTL_MS = 30 * 60 * 1000;

export type CurrentLocation = { lat: number; lng: number; age_s: number } | { status: "none" };

export interface PinStore {
  set(lat: number, lng: number): void;
  current(): CurrentLocation;
}

export function createPinStore(now: () => number): PinStore {
  let pin: { lat: number; lng: number; receivedAt: number } | undefined;
  return {
    set(lat, lng) {
      pin = { lat, lng, receivedAt: now() };
    },
    current() {
      if (!pin || now() - pin.receivedAt > PIN_TTL_MS) {
        pin = undefined;
        return { status: "none" };
      }
      return { lat: pin.lat, lng: pin.lng, age_s: Math.floor((now() - pin.receivedAt) / 1000) };
    },
  };
}

type Location = { latitude: unknown; longitude: unknown };
type RawUpdate = {
  message?: { location?: Location; from?: { id?: unknown }; chat?: { type?: unknown } };
};

/** Consumes only the owner's private location pin. Edited messages (live location) always pass. */
export function handlePinUpdate(
  update: unknown,
  ownerId: string | undefined,
  store: PinStore,
): "consume" | "pass" {
  const message = (update as RawUpdate | null)?.message;
  const location = message?.location;
  if (!ownerId || !message || !location || !message.from) return "pass";
  if (String(message.from.id) !== ownerId || message.chat?.type !== "private") return "pass";
  if (typeof location.latitude !== "number" || typeof location.longitude !== "number")
    return "pass";
  store.set(location.latitude, location.longitude);
  return "consume";
}

/** The acknowledgement receives no pin data: it is only told that a pin arrived. */
export function createPinHandler(
  ownerId: string | undefined,
  store: PinStore,
  acknowledge: () => Promise<unknown>,
): (update: unknown) => Promise<"consume" | "pass"> {
  return async (update) => {
    const verdict = handlePinUpdate(update, ownerId, store);
    if (verdict === "consume") await acknowledge();
    return verdict;
  };
}
