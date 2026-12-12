import type { AssistantMessage, Context } from "@earendil-works/pi-ai";
import { describe, expect, test, vi } from "vitest";
import { MAX_SEARCHES, runRecallAgent, type SearchArgs } from "../recall-agent.ts";

const signal = new AbortController().signal;
const input = {
  today: "2026-12-12",
  projects: ["linth"],
  turns: [{ speaker: "owner" as const, text: "the four questions?" }],
};
const args = (intent: string): SearchArgs => ({ intent, queries: [`${intent} query`] });

/** A model reply: tool calls for the given arguments, or plain text when none. */
const reply = (calls: unknown[], stopReason = calls.length ? "toolUse" : "stop") =>
  ({
    role: "assistant",
    content: calls.length
      ? calls.map((callArgs, index) => ({
          type: "toolCall",
          id: `call${index}`,
          name: "memory_search",
          arguments: callArgs,
        }))
      : [{ type: "text", text: "done" }],
    stopReason,
  }) as unknown as AssistantMessage;

function model(...replies: (AssistantMessage | Error)[]) {
  const contexts: Context[] = [];
  const complete = vi.fn((context: Context) => {
    contexts.push(structuredClone(context));
    const next = replies.shift();
    if (!next) throw new Error("unexpected model turn");
    return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
  });
  return { complete, contexts };
}

function searcher(fail: number[] = []) {
  const calls: { args: SearchArgs; exclude: string[] }[] = [];
  const search = vi.fn((searchArgs: SearchArgs, exclude: string[]) => {
    calls.push({ args: searchArgs, exclude });
    if (fail.includes(calls.length)) return Promise.reject(new Error("memory down"));
    const n = calls.length;
    return Promise.resolve({
      args: searchArgs,
      ids: [`m${n}`],
      summary: `- m${n}: found`,
      value: n,
    });
  });
  return { search, calls };
}

describe("runRecallAgent", () => {
  test("may decide not to search", async () => {
    const { complete } = model(reply([]));
    const { search } = searcher();
    expect(await runRecallAgent(complete, search, input, signal)).toEqual([]);
    expect(search).not.toHaveBeenCalled();
    expect(complete).toHaveBeenCalledOnce();
  });

  test("reads the conversation, searches, sees the results and stops", async () => {
    const { complete, contexts } = model(reply([args("four questions")]), reply([]));
    const { search } = searcher();
    const outcomes = await runRecallAgent(complete, search, input, signal);
    expect(outcomes.map((outcome) => outcome.value)).toEqual([1]);
    expect(JSON.parse(contexts[0].messages[0].content as string)).toEqual({
      today: input.today,
      projects: input.projects,
      conversation: input.turns,
    });
    expect(contexts[0].tools?.map((tool) => tool.name)).toEqual(["memory_search"]);
    expect(contexts[1].messages.at(-1)).toMatchObject({
      role: "toolResult",
      content: [{ text: "- m1: found" }],
    });
  });

  test("a supplement search excludes what the first returned, and no model turn follows it", async () => {
    const { complete } = model(reply([args("main")]), reply([args("supplement")]));
    const { search, calls } = searcher();
    const outcomes = await runRecallAgent(complete, search, input, signal);
    expect(outcomes.map((outcome) => outcome.args.intent)).toEqual(["main", "supplement"]);
    expect(calls.map((call) => call.exclude)).toEqual([[], ["m1"]]);
    expect(complete).toHaveBeenCalledTimes(MAX_SEARCHES);
  });

  test("runs at most two searches even when one reply asks for more", async () => {
    const { complete } = model(reply([args("a"), args("b"), args("c")]));
    const { search, calls } = searcher();
    const outcomes = await runRecallAgent(complete, search, input, signal);
    expect(outcomes).toHaveLength(MAX_SEARCHES);
    expect(complete).toHaveBeenCalledOnce();
    expect(calls.map((call) => call.args.intent)).toEqual(["a", "b"]);
  });

  test.each([
    ["a failed first model turn", [new Error("model down")]],
    ["an errored first model turn", [reply([], "error")]],
    ["only invalid searches", [reply([{ intent: "", queries: [] }]), reply([])]],
  ])("throws on %s so the caller can fall back", async (_label, replies) => {
    const { complete } = model(...(replies as AssistantMessage[]));
    await expect(runRecallAgent(complete, searcher().search, input, signal)).rejects.toThrow();
  });

  test("an invalid search is reported back and the model may correct it", async () => {
    const { complete, contexts } = model(reply([{ intent: "x" }]), reply([args("fixed")]));
    const outcomes = await runRecallAgent(complete, searcher().search, input, signal);
    expect(outcomes.map((outcome) => outcome.args.intent)).toEqual(["fixed"]);
    expect(contexts[1].messages.at(-1)).toMatchObject({ role: "toolResult", isError: true });
  });

  test("keeps the first search when the second model turn or search fails", async () => {
    const afterModel = model(reply([args("main")]), new Error("model down"));
    expect(
      await runRecallAgent(afterModel.complete, searcher().search, input, signal),
    ).toHaveLength(1);
    const afterSearch = model(reply([args("main")]), reply([args("again")]));
    expect(
      await runRecallAgent(afterSearch.complete, searcher([2]).search, input, signal),
    ).toHaveLength(1);
  });

  test("a failed first search propagates", async () => {
    const { complete } = model(reply([args("main")]));
    await expect(runRecallAgent(complete, searcher([1]).search, input, signal)).rejects.toThrow(
      "memory down",
    );
  });
});
