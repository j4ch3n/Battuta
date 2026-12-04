/** Telegram location pins for CoS: each pin is put in the chat as a note, and the latest is kept for lookups. */
export type Pin = { lat: number; lng: number };

export interface PinStore {
  set(pin: Pin): void;
  current(): Pin | undefined;
}

export function createPinStore(): PinStore {
  let pin: Pin | undefined;
  return {
    set(next) {
      pin = { lat: next.lat, lng: next.lng };
    },
    current() {
      return pin ? { ...pin } : undefined;
    },
  };
}

type RawUpdate = {
  message?: {
    location?: { latitude?: unknown; longitude?: unknown };
    from?: { id?: unknown };
    chat?: { type?: unknown };
  };
};

/** The owner's private location pin, or undefined. Edited (live) locations and other chats are not pins. */
export function parsePin(update: unknown, ownerId: string | undefined): Pin | undefined {
  const message = (update as RawUpdate | null)?.message;
  const location = message?.location;
  if (!ownerId || !message || !location || !message.from) return undefined;
  if (String(message.from.id) !== ownerId || message.chat?.type !== "private") return undefined;
  if (typeof location.latitude !== "number" || typeof location.longitude !== "number")
    return undefined;
  return { lat: location.latitude, lng: location.longitude };
}

/** Consumes the owner's pin and hands it to `onPin`, which puts it in the chat. Everything else passes. */
export function createPinHandler(
  ownerId: string | undefined,
  onPin: (pin: Pin) => Promise<unknown>,
): (update: unknown) => Promise<"consume" | "pass"> {
  return async (update) => {
    const pin = parsePin(update, ownerId);
    if (!pin) return "pass";
    await onPin(pin);
    return "consume";
  };
}
