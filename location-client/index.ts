import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { sendTelegramView } from "@llblab/pi-telegram/delivery";
import { registerTelegramUpdateHandler } from "@llblab/pi-telegram/updates";
import { Type } from "typebox";
import { createPinHandler, createPinStore } from "./pin.ts";

const ACKNOWLEDGEMENT = "Got your location for 30 minutes. What should I search near here?";

export default function locationClient(pi: ExtensionAPI) {
  const store = createPinStore(() => Date.now());
  const unregister = registerTelegramUpdateHandler(
    createPinHandler(process.env.TELEGRAM_ALLOWED_USER_ID, store, () =>
      sendTelegramView({ text: ACKNOWLEDGEMENT }, { scope: { kind: "instance" } }),
    ),
  );
  pi.registerTool({
    name: "current_location",
    label: "Current location",
    description:
      'The owner\'s latest Telegram location pin: {lat, lng, age_s}, or {status: "none"} after 30 minutes.',
    parameters: Type.Object({}),
    execute: () =>
      Promise.resolve({
        content: [{ type: "text" as const, text: JSON.stringify(store.current()) }],
        details: undefined,
      }),
  });
  pi.on("session_shutdown", () => unregister());
}
