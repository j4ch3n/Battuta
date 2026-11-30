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
const INTERNAL_MARKER = "<!-- internal -->";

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
    const message = entry.message as { role?: unknown; content?: unknown } | undefined;
    if (message?.role !== "assistant" || !Array.isArray(message.content)) return false;
    return message.content.some(
      (block: unknown) =>
        typeof block === "object" &&
        block !== null &&
        (block as { type?: unknown }).type === "text" &&
        typeof (block as { text?: unknown }).text === "string" &&
        (block as { text: string }).text.split(INTERNAL_MARKER).join("").trim() !== "",
    );
  });
}
