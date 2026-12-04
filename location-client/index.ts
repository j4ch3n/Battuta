import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { sendTelegramView } from "@llblab/pi-telegram/delivery";
import { registerTelegramUpdateHandler } from "@llblab/pi-telegram/updates";
import { Type } from "typebox";
import { createPinHandler, createPinStore } from "./pin.ts";

const ACKNOWLEDGEMENT = "Got your location. What should I search near here?";

export default function locationClient(pi: ExtensionAPI) {
  const store = createPinStore();
  const unregister = registerTelegramUpdateHandler(
    createPinHandler(process.env.TELEGRAM_ALLOWED_USER_ID, (pin) => {
      store.set(pin);
      // The note joins the chat history for the owner's next message; it starts no turn of its own.
      pi.sendMessage(
        {
          customType: "location-pin",
          content: `The owner shared a location pin at ${pin.lat}, ${pin.lng}.`,
          display: true,
        },
        { deliverAs: "nextTurn" },
      );
      return sendTelegramView({ text: ACKNOWLEDGEMENT }, { scope: { kind: "instance" } });
    }),
  );
  pi.registerTool({
    name: "current_location",
    label: "Current location",
    description:
      'The owner\'s latest Telegram location pin as {lat, lng}, or {status: "none"} if none was shared.',
    parameters: Type.Object({}),
    execute: () =>
      Promise.resolve({
        content: [
          { type: "text" as const, text: JSON.stringify(store.current() ?? { status: "none" }) },
        ],
        details: undefined,
      }),
  });
  pi.on("session_shutdown", () => unregister());
}
