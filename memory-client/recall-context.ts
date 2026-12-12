import { redact } from "./privacy.ts";
import { collectMessages } from "./session-messages.ts";

/** Owner turns the recall sub-agent sees, the current message included, with the assistant replies between them. */
export const CONTEXT_OWNER_TURNS = 3;
const MESSAGE_CHARS = 1_500;
const CONTEXT_CHARS = 4_000;
/** Below this weight a message carries no meaning to recall for ("ok", "thanks", "好的"). */
export const MIN_RECALL_WEIGHT = 9;
/** A CJK character carries about as much meaning as a short word. */
const CJK_WEIGHT = 3;
const CJK = /[぀-ヿ㐀-䶿一-鿿가-힯]/gu;
// Channel metadata the bot runtime adds to owner messages; it carries no meaning for search.
const MARKERS = /\[(?:telegram|reply\|from:[^\]]*)\]|\[time\][^\n]*/giu;

export interface Turn {
  speaker: "owner" | "assistant";
  text: string;
}

export function stripChannelMetadata(text: string): string {
  return text
    .replace(MARKERS, " ")
    .replace(/[ \t]+/g, " ")
    .replace(/\s*\n\s*/g, "\n")
    .trim();
}

/** Letters and digits count once, CJK characters count more; punctuation and spaces count nothing. */
export function worthRecall(text: string): boolean {
  const clean = stripChannelMetadata(text);
  const cjk = clean.match(CJK)?.length ?? 0;
  const other = clean.replace(CJK, "").match(/[\p{L}\p{N}]/gu)?.length ?? 0;
  return other + cjk * CJK_WEIGHT >= MIN_RECALL_WEIGHT;
}

/**
 * The conversation the recall sub-agent reads: the last owner turns from the session branch with the
 * assistant replies between them, then the current message, metadata stripped, oldest first. The current
 * message is always kept; older messages are dropped first when the whole exceeds the size cap.
 */
export function recallTurns(entries: readonly unknown[], current: string): Turn[] {
  const now = stripChannelMetadata(redact(current)).slice(0, CONTEXT_CHARS);
  const history = collectMessages(entries).flatMap((message): Turn[] =>
    message.speaker === "owner" || message.speaker === "assistant"
      ? [{ speaker: message.speaker, text: stripChannelMetadata(message.text) }]
      : [],
  );
  const last = history.at(-1);
  if (last?.speaker === "owner" && last.text === now) history.pop();
  const kept: Turn[] = [{ speaker: "owner", text: now }];
  let owners = 1;
  let size = now.length;
  for (const turn of history.reverse()) {
    if (owners >= CONTEXT_OWNER_TURNS) break;
    if (turn.speaker === "owner") owners++;
    const text = turn.text.slice(0, MESSAGE_CHARS);
    if (!text) continue;
    if (size + text.length > CONTEXT_CHARS) break;
    size += text.length;
    kept.push({ speaker: turn.speaker, text });
  }
  return kept.reverse();
}
