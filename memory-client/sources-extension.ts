import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import {
  connectCaller,
  docTransport,
  keepSource,
  SourceError,
  webTransport,
  type ToolCaller,
} from "./source-keep.ts";

const KEEP_DEADLINE_MS = 300_000;

type Session = { call: ToolCaller; close: () => Promise<void> };
export interface SourcesDeps {
  web: (signal: AbortSignal) => Promise<Session>;
  doc: (signal: AbortSignal) => Promise<Session>;
}

const production: SourcesDeps = {
  web: (signal) => connectCaller(webTransport(), signal),
  doc: (signal) => connectCaller(docTransport(), signal),
};

const reply = (result: Record<string, unknown>, isError = false) => ({
  isError,
  content: [{ type: "text" as const, text: JSON.stringify(result) }],
  details: result,
});

/** CoS's `source_keep`: a fetched web page becomes a doc-service document other bots can read by doc_id. */
export default function sources(pi: ExtensionAPI, deps: SourcesDeps = production) {
  if (process.env.AGENT_ROLE !== "cos") return;
  pi.registerTool({
    name: "source_keep",
    label: "Keep source",
    description:
      "Store a web page's readable content in the document service and get a doc_id. Use it before handing a page to another bot, or before saving it, so nobody fetches it again. The page is fetched once more through the web tools; its text is not returned here. Pass the doc_id with the URL as a doc_cache source.",
    parameters: Type.Object(
      {
        url: Type.String({ description: "The http(s) address of the page" }),
        title: Type.Optional(Type.String({ description: "A short title for the page" })),
      },
      { additionalProperties: false },
    ),
    async execute(_id, params, signal) {
      const deadline = AbortSignal.any([
        signal ?? new AbortController().signal,
        AbortSignal.timeout(KEEP_DEADLINE_MS),
      ]);
      const sessions: Session[] = [];
      try {
        const open = async (make: SourcesDeps["web"]) => {
          const session = await make(deadline);
          sessions.push(session);
          return session.call;
        };
        const kept = await keepSource(
          params,
          { web: await open(deps.web), doc: await open(deps.doc) },
          deadline,
        );
        return reply({ status: "kept", ...kept });
      } catch (error) {
        const code = error instanceof SourceError ? error.code : "unavailable";
        const message = error instanceof Error ? error.message.slice(0, 300) : "unexpected failure";
        return reply({ status: "failed", code, error: message }, true);
      } finally {
        await Promise.allSettled(sessions.map((session) => session.close()));
      }
    },
  });
}
