# Assignment Watch

Pi extension that tells the agent when a worker claims an assignment.

- Subscribes to assignment changes over Supabase Realtime; nothing is polled.
- Queues a one-line `[Assignment system notice, for information only]` notice for the agent's next turn; it never starts a turn of its own.
- Shows the notice before the message that started the turn and labels that message with its sender, so the notice is never read as part of it.

See [assignments](../docs/assignments.md) for the change stream.
