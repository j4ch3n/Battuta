import type { EventStreamLike, Message, StreamEvent } from "../claude-inactivity.ts";

/** pi-ai's EventStream semantics: push, end, async iteration, and a result settled by the terminal event. */
export class FakeStream implements EventStreamLike {
  private queue: StreamEvent[] = [];
  private waiting: Array<(value: IteratorResult<StreamEvent>) => void> = [];
  done = false;
  private resolveResult!: (message: Message) => void;
  private readonly final = new Promise<Message>((resolve) => (this.resolveResult = resolve));
  push(event: StreamEvent): void {
    if (this.done) return;
    if (event.type === "done" || event.type === "error") {
      this.done = true;
      this.resolveResult((event.message ?? event.error)!);
    }
    const waiter = this.waiting.shift();
    if (waiter) waiter({ value: event, done: false });
    else this.queue.push(event);
  }
  end(result?: Message): void {
    this.done = true;
    if (result) this.resolveResult(result);
    for (const waiter of this.waiting.splice(0)) waiter({ value: undefined, done: true });
  }
  async *[Symbol.asyncIterator](): AsyncIterator<StreamEvent> {
    for (;;) {
      if (this.queue.length) yield this.queue.shift()!;
      else if (this.done) return;
      else {
        const next = await new Promise<IteratorResult<StreamEvent>>((resolve) =>
          this.waiting.push(resolve),
        );
        if (next.done) return;
        yield next.value;
      }
    }
  }
  result(): Promise<Message> {
    return this.final;
  }
}
