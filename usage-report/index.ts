import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { registerTelegramCommand } from "@llblab/pi-telegram/commands";
import { sendTelegramView } from "@llblab/pi-telegram/delivery";
import { runCli, usageSummary } from "./usage.ts";

export default function usageReport(pi: ExtensionAPI) {
  let unregister: (() => void) | undefined;
  pi.on("session_start", () => {
    unregister?.();
    unregister = registerTelegramCommand({
      name: "usage",
      description: "Claude and Antigravity quota",
      showInMenu: true,
      emoji: "📊",
      handler: async (ctx) => {
        const text = await usageSummary(runCli, () => new Date());
        // ctx.reply sends plain text; the delivery API renders the summary's Markdown.
        const sent = await sendTelegramView(
          { text, parseMode: "markdown" },
          { scope: { kind: "instance" } },
        );
        if (!sent.ok) await ctx.reply(`Usage summary could not be delivered: ${sent.message}`);
      },
    });
  });
  pi.on("session_shutdown", () => {
    unregister?.();
    unregister = undefined;
  });
}
