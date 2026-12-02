// Pure CoS owner-update rules: which deliveries are owner-relevant transitions and whether
// they were already handled. No I/O; index.ts supplies messages and session entries.
import {
  MessageRef,
  reference,
  referenceKey,
  validate,
  type Message,
  type MessageContent,
  type MessageReference,
} from "./schemas.ts";

export type Transition = "complete" | "blocked";
export type OwnerUpdate = "report" | "already_reported" | "none";
export type Ledger = Map<string, string>;
export const OWNER_UPDATE_ENTRY = "agent-mail-owner-update";

// Structural subset of Pi session entries, so callers and tests need no runtime types.
export type BranchEntry = {
  type: string;
  customType?: string;
  details?: unknown;
  data?: unknown;
  message?: unknown;
};

export function transitionOf(
  message: Pick<Message, "sender" | "content">,
  role: string,
): Transition | null {
  if (role !== "cos" || message.sender !== "manager") return null;
  const state = message.content.result?.state;
  return state === "complete" || state === "blocked" ? state : null;
}

const normalized = (text: string) => text.trim().toLowerCase().replace(/\s+/g, " ");

export function fingerprint(transition: Transition, content: MessageContent): string {
  return transition === "complete"
    ? "complete"
    : `blocked:${normalized(content.result?.blocker ?? "")}`;
}

// The commission is the earliest CoS→Manager message reachable from the delivered message.
export function commissionKey(message: Message, chain: readonly Message[]): string {
  const origin = chain
    .filter((candidate) => candidate.sender === "cos" && candidate.recipient === "manager")
    .reduce<Message | undefined>(
      (earliest, candidate) =>
        !earliest || Date.parse(candidate.created_at) < Date.parse(earliest.created_at)
          ? candidate
          : earliest,
      undefined,
    );
  return referenceKey(reference(origin ?? message));
}

export function restoreLedger(entries: readonly BranchEntry[]): Ledger {
  const ledger: Ledger = new Map();
  for (const entry of entries) {
    if (entry.type !== "custom" || entry.customType !== OWNER_UPDATE_ENTRY) continue;
    const data = entry.data as { commission?: unknown; fingerprint?: unknown } | undefined;
    if (typeof data?.commission !== "string" || typeof data.fingerprint !== "string") continue;
    ledger.set(data.commission, data.fingerprint);
  }
  return ledger;
}

export const isNew = (ledger: Ledger, key: string, fp: string) => ledger.get(key) !== fp;

const refKeyOf = (value: unknown) => {
  try {
    return referenceKey(validate(MessageRef, value));
  } catch {
    return undefined;
  }
};

// True when an assistant message after the delivered mail entry has owner-visible text.
export function turnHasOwnerText(
  entries: readonly BranchEntry[],
  sinceRef: MessageReference,
): boolean {
  const target = referenceKey(sinceRef);
  let start = entries.length - 1;
  while (
    start >= 0 &&
    !(
      entries[start].type === "custom_message" &&
      entries[start].customType === "agent-mail" &&
      refKeyOf((entries[start].details as { message_ref?: unknown } | undefined)?.message_ref) ===
        target
    )
  )
    start--;
  if (start < 0) return false;
  return entries.slice(start + 1).some((entry) => {
    if (entry.type !== "message") return false;
    const message = entry.message as
      { role?: unknown; content?: unknown; stopReason?: unknown } | undefined;
    if (message?.role !== "assistant" || !Array.isArray(message.content)) return false;
    // pi-telegram does not deliver failed or aborted turns as replies.
    if (message.stopReason === "error" || message.stopReason === "aborted") return false;
    // Any text block counts, including pre-tool text, which pi-telegram sends as its own segment.
    return message.content.some(
      (block: unknown) =>
        typeof block === "object" &&
        block !== null &&
        (block as { type?: unknown }).type === "text" &&
        typeof (block as { text?: unknown }).text === "string" &&
        ownerVisible((block as { text: string }).text) !== "",
    );
  });
}

// Mirrors stripTelegramCommentMarkupForDelivery in @llblab/pi-telegram@0.60.1: closed HTML
// comments are removed everywhere (no fenced-code exception), a comment alone on a line takes
// its list or quote prefix with it, and text from an unclosed or partial "<!--" is dropped.
function ownerVisible(markdown: string): string {
  let result = "";
  let offset = 0;
  while (offset < markdown.length) {
    const start = markdown.indexOf("<!--", offset);
    if (start === -1) {
      result += markdown.slice(offset);
      break;
    }
    const close = markdown.indexOf("-->", start + 4);
    const lineStart = markdown.lastIndexOf("\n", start - 1) + 1;
    const afterComment = close === -1 ? markdown.length : close + 3;
    const newlineAfter = markdown.indexOf("\n", afterComment);
    const lineEnd = newlineAfter === -1 ? markdown.length : newlineAfter;
    const ownsLine =
      /^[ \t]*(?:(?:>[ \t]*)+)?(?:(?:[-+*]|\d+[.)])[ \t]+)?$/u.test(
        markdown.slice(lineStart, start),
      ) && markdown.slice(afterComment, lineEnd).trim() === "";
    result += markdown.slice(offset, ownsLine ? lineStart : start);
    if (close === -1) break;
    offset = ownsLine ? (newlineAfter === -1 ? markdown.length : newlineAfter + 1) : afterComment;
  }
  const open = result.indexOf("<!--");
  const cut = open >= 0 ? open : (result.match(/<(?:!-?)?$/u)?.index ?? -1);
  return (cut >= 0 ? result.slice(0, cut) : result).trim();
}
