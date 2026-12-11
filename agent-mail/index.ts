import { randomUUID } from "node:crypto";
import {
  createClient,
  REALTIME_SUBSCRIBE_STATES,
  type SupabaseClient,
} from "@supabase/supabase-js";
import { Type, type TSchema } from "typebox";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import {
  envelope,
  MessageRef,
  reference,
  referenceKey,
  replyRequest,
  replyTool,
  BotName,
  SendArguments,
  sendRequest,
  sendTool,
  StoredMessage,
  validate,
  validateCoverage,
  type Message,
  type MessageReference,
} from "./schemas.ts";

import {
  commissionKey,
  fingerprint,
  isNew,
  OWNER_UPDATE_ENTRY,
  restoreLedger,
  transitionOf,
  turnHasOwnerText,
  type Ledger,
  type OwnerUpdate,
} from "./owner-updates.ts";
import { checkSendRoute } from "./routing.ts";
import { invokeMail, sendProgrammaticMail, UncertainWriteError } from "./transport.ts";

const required = (key: string) => {
  const value = process.env[key];
  if (!value) throw new Error(`Missing ${key}`);
  return value;
};
const unwrap = <T>(result: { data: T | null; error: { message: string } | null }): T => {
  if (result.error) throw new Error(result.error.message);
  if (result.data === null) throw new Error("Empty Supabase response");
  return result.data;
};
type Load = (ref: MessageReference) => Promise<Message>;
const loader = (db: SupabaseClient): Load => {
  const cache = new Map<string, Message>();
  return async (ref) => {
    const key = referenceKey(ref);
    if (cache.has(key)) return cache.get(key)!;
    const message = validate(
      StoredMessage,
      unwrap(
        await db
          .from("agent_messages")
          .select("*")
          .eq("conversation_id", ref.conversation_id)
          .eq("id", ref.id)
          .single(),
      ),
    );
    cache.set(key, message);
    return message;
  };
};
// Follows each reference back through in_reply_to; visit returns true to stop that path.
async function walkChain(
  refs: readonly MessageReference[],
  load: Load,
  visit: (message: Message) => boolean | void,
) {
  for (const ref of refs) {
    let cursor: MessageReference | null = ref;
    const seen = new Set<string>();
    while (cursor && !seen.has(referenceKey(cursor))) {
      seen.add(referenceKey(cursor));
      const message = await load(cursor);
      if (visit(message)) break;
      cursor =
        message.in_reply_to === null
          ? null
          : { conversation_id: message.conversation_id, id: message.in_reply_to };
    }
  }
}

export default function (pi: ExtensionAPI) {
  const role = validate(BotName, required("AGENT_ID"));
  const log = (event: string, error?: unknown) =>
    console.error(
      `[agent-mail:${role}] ${event}${error ? `: ${error instanceof Error ? error.message : JSON.stringify(error)}` : ""}`,
    );
  let db: SupabaseClient | undefined;
  let ctx: ExtensionContext | undefined;
  let live = false;
  let generation = 0;
  let channel: ReturnType<SupabaseClient["channel"]> | undefined;
  let timer: ReturnType<typeof setInterval> | undefined;
  let running = false;
  let pending = false;
  const delivering = new Set<string>();
  const accepted = new Map<string, MessageReference>();
  const acknowledged = new Set<string>();
  const deliveryRows = new Map<string, Message>();
  const obligations = new Map<string, Message>();
  const corrections = new Map<string, number>();
  const uncertain = new Set<string>();
  const reported = new Set<string>();
  const maxCorrections = 2;
  // CoS only: owner-relevant transitions awaiting an owner-visible update in this turn.
  type OwnerUpdateRecord = {
    commission: string;
    fingerprint: string;
    message_ref: MessageReference;
  };
  const deliveryOwnerUpdates = new Map<string, OwnerUpdateRecord>();
  const pendingOwnerUpdates = new Map<string, OwnerUpdateRecord & { corrections: number }>();
  let ownerLedger: Ledger = new Map();
  // Manager only: the last agent loop's failed message, the mail it was handling, and recent escalations.
  let failed: { provider?: string; model?: string; errorMessage?: string } | undefined;
  let source: Message | undefined;
  const escalated = new Map<string, number>();

  async function ownerUpdateFor(
    row: Message,
    load: Load,
  ): Promise<{ owner_update: OwnerUpdate; record?: OwnerUpdateRecord }> {
    const transition = transitionOf(row, role);
    if (!transition) return { owner_update: "none" };
    const chain: Message[] = [];
    const start = [
      ...(row.content.related_messages ?? []),
      ...(row.in_reply_to === null
        ? []
        : [{ conversation_id: row.conversation_id, id: row.in_reply_to }]),
    ];
    try {
      await walkChain(start, load, (message) => {
        chain.push(message);
      });
    } catch (error) {
      log("Commission lookup failed; keying owner update by message", error);
    }
    const record = {
      commission: commissionKey(row, chain),
      fingerprint: fingerprint(transition, row.content),
      message_ref: reference(row),
    };
    const handled =
      !isNew(ownerLedger, record.commission, record.fingerprint) ||
      [...deliveryOwnerUpdates.values(), ...pendingOwnerUpdates.values()].some(
        (other) =>
          other.commission === record.commission && other.fingerprint === record.fingerprint,
      );
    return handled ? { owner_update: "already_reported" } : { owner_update: "report", record };
  }

  function settleOwnerUpdate(key: string, handled: "reported" | "withheld") {
    const update = pendingOwnerUpdates.get(key);
    if (!update) return;
    pendingOwnerUpdates.delete(key);
    ownerLedger.set(update.commission, update.fingerprint);
    pi.appendEntry(OWNER_UPDATE_ENTRY, {
      commission: update.commission,
      fingerprint: update.fingerprint,
      message_ref: update.message_ref,
      handled,
    });
  }

  const inSession = (ref: MessageReference) =>
    ctx?.sessionManager.getBranch().some((entry) => {
      if (entry.type !== "custom_message" || entry.customType !== "agent-mail") return false;
      const details = entry.details as { message_ref?: unknown } | undefined;
      try {
        return referenceKey(validate(MessageRef, details?.message_ref)) === referenceKey(ref);
      } catch {
        return false;
      }
    }) ?? false;

  async function invoke(body: Record<string, unknown>, signal?: AbortSignal) {
    if (!db || !live) throw new Error("Agent mail is disconnected");
    return invokeMail(db, body, signal);
  }

  async function acknowledge(ref: MessageReference, token: number) {
    await invoke({ operation: "read", recipient_role: role, message_ref: ref });
    if (token !== generation || !live) return;
    const key = referenceKey(ref);
    accepted.delete(key);
    acknowledged.add(key);
    log(`Pi accepted ${key}`);
  }

  async function reconcile() {
    if (!live || !db) return;
    if (running) {
      pending = true;
      return;
    }
    running = true;
    const token = generation;
    try {
      for (const ref of accepted.values()) {
        try {
          await acknowledge(ref, token);
        } catch (error) {
          log("Read acknowledgement retry failed", error);
        }
        if (!live || token !== generation) return;
      }
      // Fetch before delivery changes statuses; read requests must not starve new mail.
      const rows: Message[] = [];
      for (let offset = 0; ; offset += 20) {
        const page = validate(
          Type.Array(StoredMessage),
          unwrap(
            await db
              .from("agent_messages")
              .select("*")
              .eq("recipient", role)
              .or("status.eq.created,and(status.eq.read,response_due.not.is.null)")
              .order("created_at")
              .order("conversation_id")
              .order("id")
              .range(offset, offset + 19),
          ),
        );
        rows.push(...page);
        if (!live || token !== generation) return;
        if (page.length < 20) break;
      }
      if (!live || token !== generation) return;
      const load = loader(db);
      for (const row of rows) {
        if (!live || token !== generation) break;
        const ref = reference(row),
          key = referenceKey(ref);
        if (row.status === "read" && row.response_due !== null) obligations.set(key, row);
        if (delivering.has(key) || acknowledged.has(key) || accepted.has(key)) continue;
        if (inSession(ref)) {
          if (row.response_due !== null) obligations.set(key, row);
          accepted.set(key, ref);
          try {
            await acknowledge(ref, token);
          } catch (error) {
            log("Recovery acknowledgement failed", error);
          }
          continue;
        }
        const owner = role === "cos" ? await ownerUpdateFor(row, load) : undefined;
        if (!live || token !== generation) break;
        delivering.add(key);
        deliveryRows.set(key, row);
        if (owner?.record) deliveryOwnerUpdates.set(key, owner.record);
        const ownerField = owner ? { owner_update: owner.owner_update } : {};
        try {
          pi.sendMessage(
            {
              customType: "agent-mail",
              content: JSON.stringify({ ...envelope(row), ...ownerField }),
              display: true,
              details: { message_ref: ref, ...ownerField },
            },
            { triggerTurn: true, deliverAs: row.delivery === "steer" ? "steer" : "followUp" },
          );
        } catch (error) {
          delivering.delete(key);
          deliveryRows.delete(key);
          deliveryOwnerUpdates.delete(key);
          log("Delivery failed", error);
        }
      }
    } catch (error) {
      if (live) log("Reconciliation failed", error);
    } finally {
      running = false;
      if (pending && live) {
        pending = false;
        queueMicrotask(() => void reconcile());
      }
    }
  }

  // Pi appends custom messages before message_start. Never mark read on socket receipt.
  pi.on("message_start", async (event) => {
    if (event.message.role !== "custom" || event.message.customType !== "agent-mail" || !live)
      return;
    const ref = validate(
      MessageRef,
      (event.message.details as { message_ref?: unknown } | undefined)?.message_ref,
    );
    const key = referenceKey(ref);
    if (!delivering.has(key)) return;
    const token = generation;
    const row = deliveryRows.get(key);
    if (row && row.response_due !== null) obligations.set(key, row);
    source = row;
    deliveryRows.delete(key);
    delivering.delete(key);
    const ownerUpdate = deliveryOwnerUpdates.get(key);
    deliveryOwnerUpdates.delete(key);
    if (ownerUpdate) pendingOwnerUpdates.set(key, { ...ownerUpdate, corrections: 0 });
    accepted.set(key, ref);
    try {
      await acknowledge(ref, token);
    } catch (error) {
      log("Read acknowledgement failed; will retry", error);
    }
  });

  type Agent = { role: string; sessionId: string };
  type Request = ReturnType<typeof sendRequest> | ReturnType<typeof replyRequest>;
  type Prepare = (agent: Agent, args: unknown) => Promise<Request>;

  async function claimant(assignmentId: string) {
    if (!db) throw new Error("Agent mail is disconnected");
    const response = await db.rpc("agent_mail_assignment_claimant", {
      p_assignment_id: assignmentId,
    });
    if (response.error) throw new Error(response.error.message);
    return (response.data as string | null) ?? null;
  }
  const prepareSend: Prepare = async (agent, args) => {
    const { assignment_id } = validate(SendArguments, args);
    const request = sendRequest(agent, args);
    await checkSendRoute({
      sender: agent.role,
      recipient: request.recipient_role,
      assignmentId: assignment_id,
      claimant,
    });
    return request;
  };
  const prepareReply: Prepare = (agent, args) => Promise.resolve(replyRequest(agent, args));

  async function submit(
    prepare: Prepare,
    args: unknown,
    context: ExtensionContext,
    signal?: AbortSignal,
  ) {
    const agent = {
      role,
      sessionId: validate(
        MessageRef.properties.conversation_id,
        context.sessionManager.getSessionId(),
      ),
    };
    const request = await prepare(agent, args);
    if (!db) throw new Error("Agent mail is disconnected");
    const load = loader(db);
    const parent = "parent" in request ? await load(request.parent) : null;
    if (parent && (parent.recipient !== role || parent.status !== "read")) {
      throw new Error(
        "Reply parent is not addressed to this role, not accepted, or already answered",
      );
    }
    const recipient = "recipient_role" in request ? request.recipient_role : parent!.sender;
    const refs = [
      ...(request.content.related_messages ?? []),
      ...("parent" in request ? [request.parent] : []),
    ];
    const requests: Message["content"][] = [];
    await walkChain(refs, load, (message) => {
      if (!(
        (message.sender === role && message.recipient === recipient) ||
        (message.sender === recipient && message.recipient === role)
      )) {
        throw new Error(
          "related_messages must reference an existing exchange between these participants",
        );
      }
      if (request.content.result?.state !== "complete") return true;
      if (message.recipient === role && message.content.requirements) {
        requests.push(message.content);
        return true;
      }
      return false;
    });
    validateCoverage(request.content, requests);
    const parentKey = "parent" in request ? referenceKey(request.parent) : undefined;
    if (parentKey && uncertain.has(parentKey))
      throw new Error(
        "Previous reply delivery is uncertain; reconcile or escalate before another write",
      );
    // Persist before the write: a crash before receiving its result is also ambiguous.
    if (parentKey) {
      uncertain.add(parentKey);
      pi.appendEntry("agent-mail-uncertain", {
        parent: "parent" in request ? request.parent : null,
        resolved: false,
      });
    }
    let row: Message;
    try {
      const response = await invoke(request, signal);
      try {
        row = validate(StoredMessage, response);
      } catch (error) {
        throw new UncertainWriteError(
          `Stored mail response could not be validated: ${String(error)}`,
        );
      }
    } catch (error) {
      if (parentKey && !(error instanceof UncertainWriteError)) {
        uncertain.delete(parentKey);
        pi.appendEntry("agent-mail-uncertain", {
          parent: "parent" in request ? request.parent : null,
          resolved: true,
        });
      }
      throw error;
    }
    if (parentKey) {
      obligations.delete(parentKey);
      corrections.delete(parentKey);
      uncertain.delete(parentKey);
      pi.appendEntry("agent-mail-uncertain", {
        parent: "parent" in request ? request.parent : null,
        resolved: true,
      });
    }
    return {
      content: [{ type: "text" as const, text: JSON.stringify(envelope(row)) }],
      details: { message_ref: reference(row), status: row.status, response_due: row.response_due },
    };
  }
  for (const [tool, prepare] of [
    [sendTool, prepareSend],
    [replyTool, prepareReply],
  ] as const) {
    pi.registerTool<TSchema>({
      ...tool,
      promptSnippet:
        "Send or reply with the shared structured JSON contract; ordinary text does not send mail.",
      promptGuidelines: [
        "Answer incoming mail that expects a response with reply_agent_message. State an honest conclusion, clarification or progress; never invent completion evidence.",
      ],
      async execute(_callId, args, signal, _onUpdate, context) {
        return submit(prepare, args, context, signal);
      },
    });
  }

  pi.on("agent_before_settle", async (event, context) => {
    if (!live || !db || event.outcome !== "completed") return;
    const token = generation;
    const reminders: Message[] = [];
    for (const [key, message] of obligations) {
      // A transport error can occur after a committed reply. Never blindly replay it.
      let current: Message;
      try {
        current = validate(
          StoredMessage,
          unwrap(
            await db
              .from("agent_messages")
              .select("*")
              .eq("conversation_id", message.conversation_id)
              .eq("id", message.id)
              .single(),
          ),
        );
      } catch (error) {
        log("Cannot reconcile required reply", error);
        if (!reported.has(key)) {
          context.ui.notify(
            "Agent mail reply state could not be verified; unresolved mail remains pending",
            "error",
          );
          reported.add(key);
        }
        continue;
      }
      if (!live || token !== generation) return;
      if (current.status === "replied") {
        obligations.delete(key);
        uncertain.delete(key);
        corrections.delete(key);
        continue;
      }
      if (current.status !== "read") continue; // Never ask for a reply before acceptance/acknowledgement.
      if (uncertain.has(key) || (corrections.get(key) ?? 0) >= maxCorrections) {
        if (!reported.has(key)) {
          const reason = uncertain.has(key)
            ? "Previous reply delivery is uncertain"
            : "Agent did not send a required reply after two correction turns";
          context.ui.notify(
            `${reason}: ${key}. Keep this request unresolved and escalate the communication blocker.`,
            "error",
          );
          pi.appendEntry("agent-mail-reply-failure", { message_ref: reference(current), reason });
          reported.add(key);
        }
        continue;
      }
      if (reminders.length < 5) {
        corrections.set(key, (corrections.get(key) ?? 0) + 1);
        reminders.push(current);
      }
    }
    const entries = [];
    if (reminders.length) {
      const cosGuidance =
        role === "cos"
          ? ' If answering requires an owner decision that has not yet arrived, reply with result.state "in_progress" instead of "complete". When no owner-facing Telegram message is needed after replying, end your turn with only <!-- internal --> so nothing is sent to Telegram.'
          : "";
      entries.push({
        type: "custom_message" as const,
        customType: "agent-mail-reply-required",
        display: true,
        content: `These accepted messages require a stored reply. Use reply_agent_message with each message_ref as parent and the shared content schema. Ordinary assistant text does not send mail. Give a supported answer, focused clarification, or honest progress; do not fabricate work, evidence, or decisions.${cosGuidance}\n${JSON.stringify(reminders.map(envelope))}`,
        details: { message_refs: reminders.map(reference) },
      });
    }
    // One correction per owner-relevant transition; afterwards silence is respected.
    const owed: MessageReference[] = [];
    const branch = context.sessionManager.getBranch();
    for (const [key, update] of pendingOwnerUpdates) {
      if (turnHasOwnerText(branch, update.message_ref)) settleOwnerUpdate(key, "reported");
      else if (update.corrections === 0) {
        update.corrections = 1;
        owed.push(update.message_ref);
      } else settleOwnerUpdate(key, "withheld");
    }
    if (owed.length) {
      entries.push({
        type: "custom_message" as const,
        customType: "agent-mail-owner-update-required",
        display: true,
        content: `These delivered results are new owner-relevant transitions (owner_update "report"), and this turn has no owner-facing text. Write one short plain update for the owner: what changed, the evidence-backed state, and the single decision needed, if any. Do not overstate review, approval, merge, or deployment. If a standing owner opt-out or cadence applies, end your turn with only <!-- internal -->.\n${JSON.stringify(owed)}`,
        details: { message_refs: owed },
      });
    }
    if (!entries.length) return;
    return { continue: true, entries };
  });

  // A failed model turn cannot send mail itself, so the runner boundary tells CoS.
  pi.on("agent_end", (event) => {
    const last = [...event.messages].reverse().find((message) => message.role === "assistant");
    failed = last?.stopReason === "error" ? last : undefined;
  });
  // Pi's retries have finished by now, so a recovered error never gets here.
  pi.on("agent_settled", async (event, context) => {
    const failure = event.aborted ? undefined : failed;
    const from = source;
    failed = source = undefined;
    if (role !== "manager" || !failure || !db || !live) return;
    const error = failure.errorMessage?.trim().slice(0, 1000) || "no error text";
    const origin = from && referenceKey(reference(from));
    // One per failure signature and three in total per ten minutes.
    const now = Date.now();
    for (const [key, at] of escalated) if (now - at >= 600_000) escalated.delete(key);
    if (escalated.has(origin ?? error) || escalated.size >= 3) return;
    escalated.set(origin ?? error, now);
    try {
      await sendProgrammaticMail(db, {
        senderRole: role,
        recipientRole: "cos",
        conversationId: context.sessionManager.getSessionId(),
        content: {
          project: from?.content.project ?? "battuta",
          objective: "A Manager turn failed after retries; its work may be incomplete.",
          body: `provider: ${failure.provider ?? "unknown"}\nmodel: ${failure.model ?? "unknown"}\nerror: ${error}\nsource message: ${origin ?? "none"}\ntime: ${new Date(now).toISOString()}`,
        },
      });
    } catch (error) {
      log("Failure escalation to CoS failed", error);
    }
  });

  async function stop() {
    live = false;
    generation++;
    if (timer) clearInterval(timer);
    timer = undefined;
    if (channel && db) await db.removeChannel(channel);
    channel = undefined;
    db = undefined;
    ctx = undefined;
    delivering.clear();
    accepted.clear();
    acknowledged.clear();
    deliveryRows.clear();
    obligations.clear();
    corrections.clear();
    uncertain.clear();
    reported.clear();
    deliveryOwnerUpdates.clear();
    pendingOwnerUpdates.clear();
  }
  pi.on("session_start", async (_event, context) => {
    if (live) await stop();
    ctx = context;
    generation++;
    for (const entry of context.sessionManager.getBranch()) {
      if (entry.type !== "custom" || entry.customType !== "agent-mail-uncertain") continue;
      try {
        const data = entry.data as { parent?: unknown; resolved?: boolean };
        const key = referenceKey(validate(MessageRef, data?.parent));
        if (data.resolved) uncertain.delete(key);
        else uncertain.add(key);
      } catch {
        /* Ignore unrelated or malformed historical extension metadata. */
      }
    }
    ownerLedger = restoreLedger(context.sessionManager.getBranch());
    try {
      validate(MessageRef.properties.conversation_id, context.sessionManager.getSessionId());
      db = createClient(required("SUPABASE_URL"), required("SUPABASE_SECRET_KEY"), {
        auth: { persistSession: false, autoRefreshToken: false },
      });
      live = true;
      channel = db
        .channel(`agent-mail-${role}-${randomUUID()}`)
        .on(
          "postgres_changes",
          {
            event: "INSERT",
            schema: "public",
            table: "agent_messages",
            filter: `recipient=eq.${role}`,
          },
          () => void reconcile(),
        )
        .subscribe((state) => {
          if (state === REALTIME_SUBSCRIBE_STATES.SUBSCRIBED) void reconcile();
        });
      timer = setInterval(() => void reconcile(), 10_000);
      await reconcile();
    } catch (error) {
      await stop();
      log("Startup failed", error);
      context.ui.notify("Agent mail unavailable; check credentials and Supabase", "error");
    }
  });
  pi.on("session_shutdown", stop);
}
