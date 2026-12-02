import type { ContextEvent } from "@earendil-works/pi-coding-agent";

/** Marks a pushed claim as information from the assignment system, not mail from any sender. */
export const CLAIM_NOTICE_PREFIX = "[Assignment system notice, for information only]";
export const NOTICE = "assignment-claimed";

export type Row = {
  id?: unknown;
  project?: unknown;
  status?: unknown;
  claimed_by?: unknown;
  claimed_at?: unknown;
};
type Message = ContextEvent["messages"][number];

/** The notice for a row that just gained its claimant; renewals and other changes give none. */
export function claimNotice(change: { old?: Row; new?: Row }): string | undefined {
  const row = change.new;
  if (!row || row.status !== "in_process" || typeof row.claimed_by !== "string") return;
  if (change.old?.claimed_by) return;
  return `${CLAIM_NOTICE_PREFIX} Assignment ${String(row.id)} in ${String(row.project)} was claimed by ${row.claimed_by} at ${String(row.claimed_at)}.`;
}

const isNotice = (message: Message) => message.role === "custom" && message.customType === NOTICE;

function labelled(message: Message): Message {
  let sender: string | undefined;
  if (message.role === "user") sender = "user";
  else if (
    message.role === "custom" &&
    message.customType === "agent-mail" &&
    typeof message.content === "string"
  ) {
    try {
      const mail = JSON.parse(message.content) as { sender?: unknown };
      if (typeof mail.sender === "string") sender = mail.sender;
    } catch {
      // Unreadable mail keeps its own text; it is still shown after the notices.
    }
  }
  if (!sender || !("content" in message)) return message;
  const label = `[Message from ${sender}]\n`;
  const content =
    typeof message.content === "string"
      ? label + message.content
      : [{ type: "text" as const, text: label }, ...message.content];
  return { ...message, content } as Message;
}

/**
 * Pi adds next-turn messages after the message that starts the turn. For the model, show the notices
 * first and label that message with its sender; the stored session keeps its original order.
 */
export function orderClaimNotices(messages: Message[]): Message[] {
  const out: Message[] = [];
  for (let i = 0; i < messages.length; i++) {
    let end = i + 1;
    while (end < messages.length && isNotice(messages[end])) end++;
    if (end === i + 1 || isNotice(messages[i])) {
      out.push(messages[i]);
      continue;
    }
    out.push(...messages.slice(i + 1, end), labelled(messages[i]));
    i = end - 1;
  }
  return out;
}
