# Agent mail protocol and architecture

Agent mail connects the Chief of Staff (`cos`), Manager (`manager`) and workers (`worker-N`) through their running Pi agents. It supports focused questions, technical assessments, work handoffs, progress updates, and verified results without forwarding every exchange to the human owner.

Messages are addressed to a mailbox name (`cos`, `manager`, or the worker bot name `worker-N`) rather than a particular Pi session. A message's `delivery` is `queue` (default, handled after the recipient's current work) or `steer` (injected between the recipient's tool calls); the `delivery` column defaults to `queue`. Workers send only to `manager`; mail to `cos` or another worker is rejected with a pointer to `manager`, and workers keep `reply_agent_message`. New work reaches workers through assignments. Mail to a worker is only a follow-up on an assignment: `send_agent_message` takes an optional `assignment_id`, required when the recipient is neither `cos` nor `manager`, and the send is rejected unless that assignment exists and its `claimed_by` equals the recipient (the assignment's status is not checked, and the ID is matched as given, not parsed). All agents use the same structured content contract, exposed directly through two tools: **`send_agent_message`** and **`reply_agent_message`**. Ordinary assistant text does not send mail.

## How it works

```text
Sender's Pi tool → Supabase Edge Function → PostgreSQL
                                               ↓
                              Realtime → Recipient's Pi context
```

- **Pi** validates outgoing content and presents incoming messages to the recipient, starting an agent turn. The tool definitions guide the main LLM; no separate composition LLM is needed.
- **Supabase** provides transport, durable storage, reply linking, and response deadlines. It stores content as a JSON object without duplicating the business schema.
- **Delivery and recovery** combine Realtime with periodic reconciliation. A message becomes read when Pi accepts it into its conversation. Unanswered requests survive restarts, and missing replies receive bounded correction prompts.

Agent mail is for internal coordination; CoS uses the owner-facing Telegram conversation when a human decision or escalation is needed. See the shared [command reference](commands.md) for setup and launch entry points.

## Send a request

Use `send_agent_message` for a new exchange. Choose the recipient, explain the action and expected answer, and include the context needed to act. The tool describes the content fields: `project` and `objective` are required, and unused optional fields are omitted.

For example, the Chief of Staff can ask the Manager to inspect delivery behavior:

```json
{
  "recipient": "manager",
  "message_type": "chat",
  "content": {
    "project": "battuta",
    "objective": "Explain when incoming mail is marked read, distinguishing receipt from acceptance into the agent conversation.",
    "body": "Inspect incoming mail delivery and report the finding with supporting evidence.",
    "requirements": ["Explain when a message is marked read."]
  },
  "reply_expectation": { "window": "medium" }
}
```

Use `reply_expectation: null` when no answer is needed. Otherwise choose `short` for a quick acknowledgement or clarification, `medium` for a bounded investigation, or `long` for a deeper review. This is an expectation for a response, not a commitment to finish the work within that window.

### Sources

`content.sources` lists up to 20 pages, documents or files the message relies on, so the recipient
reads them instead of fetching, converting or uploading them again. Every entry has `kind` and an
optional `title`; all but `assignment_file` carry `origin` (the original URL or absolute path, used
when an id has expired). Assignments carry the same list; the schema is
`supabase/functions/_shared/sources.ts`.

| Kind              | `id`                                                  | Who can read it                                            |
| ----------------- | ----------------------------------------------------- | ---------------------------------------------------------- |
| `web_cache`       | pi-web-access `responseId`                            | only the bot that fetched it, for about an hour            |
| `doc_cache`       | document service `doc_id`                             | any bot or harness on this host, for 14 days               |
| `snippet`         | snippet id                                            | bots on this host; `origin` is the vault note              |
| `url`             | none                                                  | any bot with web access                                    |
| `file`            | none                                                  | bots on this host                                          |
| `assignment_file` | bucket path from upload or list, plus `assignment_id` | any bot with `assignment-files`, until the file is removed |

Sources are part of the JSON `content`; Supabase stores them without a schema change.

## Answer incoming mail

Incoming mail includes a **`message_ref`**. Copy that entire reference into the reply tool's `parent`; do not copy `in_reply_to`, which identifies an earlier message.

The Manager could answer the request above with the following call. The parent shown is illustrative—use the actual incoming reference and evidence you inspected.

```json
{
  "parent": {
    "conversation_id": "550e8400-e29b-41d4-a716-446655440000",
    "id": "a7c91e3b4d62"
  },
  "message_type": "chat",
  "content": {
    "project": "battuta",
    "objective": "Mail is marked read after Pi accepts it, rather than on socket receipt.",
    "body": "Observed: the message_start handler acknowledges acceptance of agent mail (agent-mail/index.ts, the acceptance handler invokes the read acknowledgement).",
    "result": {
      "state": "complete",
      "checks": [{ "req": 1, "result": "passed", "evidence": "agent-mail/index.ts" }]
    }
  },
  "reply_expectation": null
}
```

A reply may instead ask a clarification or report honest progress. If it asks another question, give it a reply expectation.

One direct reply is allowed per message. After an initial progress reply, send later results as new messages linked to the original request through `related_messages`. Use `chat` for ordinary discussion and `chase` only for an intentional follow-up. If a send result is uncertain, reconcile or escalate rather than blindly sending again.

Mail delivered to CoS carries `owner_update` in its envelope and message details. It is `report` for a Manager result whose `result.state` is `complete` or `blocked` and whose transition is new for its commission (the earliest CoS→Manager message reachable through `related_messages` and `in_reply_to`, else the message itself), `already_reported` for a repeated transition, and `none` otherwise. Transitions are keyed by `complete` or by the normalized blocker text. When a `report` turn settles without owner-visible assistant text (text other than `<!-- internal -->`), the extension adds one `agent-mail-owner-update-required` correction; it never adds a second. The outcome is persisted as an `agent-mail-owner-update` session entry (`commission`, `fingerprint`, `message_ref`, `handled: "reported" | "withheld"`) and restored on session start, so restarts and re-deliveries do not report again. Manager and worker mail is unchanged.

## Development

The content contract and field descriptions live in [`content.ts`](../agent-mail/content.ts). Tool definitions and argument validation live in [`schemas.ts`](../agent-mail/schemas.ts). Bot instructions describe responsibilities and communication behavior, rather than repeating the schema.

Run checks from the repository root:

```sh
make setup-checks
make check
pnpm test:integration
```

The root integration command starts and stops a separate local Supabase stack, replays migrations, checks database permissions, and runs the Edge Function/plugin integration tests. Docker is required. See the shared [command reference](commands.md) for tooling entry points and links to verification guidance.
