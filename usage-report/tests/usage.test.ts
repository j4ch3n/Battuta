import { describe, expect, it, vi } from "vitest";
import {
  countdown,
  formatUtc,
  parseAgy,
  parseClaude,
  parseClaudeReset,
  runCli,
  usageSummary,
} from "../usage.ts";

const NOW = new Date("2026-11-29T18:30:00Z");

const claudeJson = (result: string, extra: Record<string, unknown> = {}) =>
  JSON.stringify({ is_error: false, total_cost_usd: 0, result, ...extra });

const CLAUDE_USAGE = [
  "You are currently using your subscription to power your Claude Code usage",
  "",
  "Current session: 15% used · resets Nov 29, 10:09pm (UTC)",
  "Current week (all models): 36% used · resets Dec 2, 3:59am (UTC)",
  "",
  "Last 24h · 296 requests · 6 sessions",
  "  48%  Start fresh when you switch tasks · run /clear",
].join("\n");

const agyJson = (groups: unknown) =>
  JSON.stringify({ status: "SUCCESS", command: { name: "usage", data: { groups } } });

const AGY_GROUPS = [
  {
    name: "Gemini Models",
    buckets: [
      {
        id: "gemini-weekly",
        window: "weekly",
        remaining_fraction: 0.3002,
        reset_time: "2026-12-03T21:33:31Z",
      },
      {
        id: "gemini-5h",
        window: "5h",
        remaining_fraction: 0.3016,
        reset_time: "2026-11-29T20:30:02Z",
      },
    ],
  },
  {
    name: "Claude and GPT models",
    buckets: [
      { id: "3p-5h", window: "5h", remaining_fraction: 1, reset_time: "1970-01-01T00:00:00Z" },
    ],
  },
];

describe("parseClaudeReset", () => {
  it.each([
    ["2.1.332 form in UTC", "Nov 29, 10:09pm (UTC)", NOW, "2026-11-29T22:09:00.000Z"],
    ["2.1.332 form on the hour", "Dec 2, 4am (UTC)", NOW, "2026-12-02T04:00:00.000Z"],
    ["2.1.326 form on the hour", "Dec 2 at 4am (Europe/London)", NOW, "2026-12-02T04:00:00.000Z"],
    [
      "2.1.326 form in a named zone",
      "Nov 29 at 10:09pm (Europe/London)",
      NOW,
      "2026-11-29T22:09:00.000Z",
    ],
    [
      "summer time offset",
      "Jun 3, 9:00am (Europe/London)",
      new Date("2026-06-01T00:00:00Z"),
      "2026-06-03T08:00:00.000Z",
    ],
    ["midnight", "Dec 2, 12:05am (UTC)", NOW, "2026-12-02T00:05:00.000Z"],
    ["noon", "Dec 2, 12:05pm (UTC)", NOW, "2026-12-02T12:05:00.000Z"],
    [
      "year rollover",
      "Jan 2, 3:59am (UTC)",
      new Date("2026-12-30T10:00:00Z"),
      "2027-01-02T03:59:00.000Z",
    ],
    ["reset that just passed", "Nov 29, 6:15pm (UTC)", NOW, "2026-11-29T18:15:00.000Z"],
  ])("converts the %s to UTC", (_case, text, now, expected) => {
    const reset = parseClaudeReset(text, now);
    expect(reset.kind).toBe("at");
    expect(reset.kind === "at" && new Date(reset.ms).toISOString()).toBe(expected);
  });

  it.each([
    [
      "a wall time skipped by DST",
      "Mar 29, 1:30am (Europe/London)",
      new Date("2026-03-27T00:00:00Z"),
    ],
    ["an unknown zone", "Nov 30, 1:00am (Mars/Base)", NOW],
    ["a date outside the reset horizon", "Jan 5, 3:00am (UTC)", NOW],
    ["a time-only form", "10pm (UTC)", NOW],
    ["one-digit minutes", "Nov 30, 1:5am (UTC)", NOW],
    ["an invalid hour", "Nov 30, 13:00pm (UTC)", NOW],
    ["an invalid day", "Feb 30, 1:00am (UTC)", new Date("2026-02-27T00:00:00Z")],
    ["an unknown month", "Foo 30, 1:00am (UTC)", NOW],
    ["a missing zone", "Nov 30, 1:00am", NOW],
  ])("keeps %s as raw text", (_case, text, now) => {
    expect(parseClaudeReset(text, now)).toEqual({ kind: "raw", text });
  });
});

describe("parseClaude", () => {
  it("reads every quota line and ignores the advice section", () => {
    const report = parseClaude(claudeJson(CLAUDE_USAGE), NOW);
    expect(report).toEqual({
      groups: [
        {
          title: "Claude Code",
          limits: [
            {
              label: "Current session",
              usedPercent: 15,
              reset: { kind: "at", ms: Date.parse("2026-11-29T22:09:00Z") },
            },
            {
              label: "Current week (all models)",
              usedPercent: 36,
              reset: { kind: "at", ms: Date.parse("2026-12-02T03:59:00Z") },
            },
          ],
        },
      ],
    });
  });

  it("reads quota lines that carry a pace segment before the reset (2.1.346 form)", () => {
    const report = parseClaude(
      claudeJson(
        [
          "Current session: 15% used · 2h 10m of 5h · resets Nov 29, 10:09pm (UTC)",
          "Current week (all models): 36% used · day 3 of 7 · resets Dec 2, 4am (UTC)",
        ].join("\n"),
      ),
      NOW,
    );
    expect(report).toEqual({
      groups: [
        {
          title: "Claude Code",
          limits: [
            {
              label: "Current session",
              usedPercent: 15,
              reset: { kind: "at", ms: Date.parse("2026-11-29T22:09:00Z") },
            },
            {
              label: "Current week (all models)",
              usedPercent: 36,
              reset: { kind: "at", ms: Date.parse("2026-12-02T04:00:00Z") },
            },
          ],
        },
      ],
    });
  });

  it("keeps a quota line without a reset", () => {
    const report = parseClaude(claudeJson("Current session: 0% used"), NOW);
    expect(report).toEqual({
      groups: [
        {
          title: "Claude Code",
          limits: [{ label: "Current session", usedPercent: 0, reset: undefined }],
        },
      ],
    });
  });

  it.each([
    ["non-JSON output", "not json"],
    ["an error result", claudeJson("Invalid API key", { is_error: true })],
    ["a missing result", JSON.stringify({ is_error: false })],
    ["unrecognised lines", claudeJson("Usage is unavailable for API key accounts")],
  ])("reports %s as unavailable", (_case, stdout) => {
    expect(parseClaude(stdout, NOW)).toMatchObject({
      title: "Claude Code",
      error: expect.any(String) as string,
    });
  });
});

describe("parseAgy", () => {
  it("reads each group's buckets and marks untouched groups as unused", () => {
    expect(parseAgy(agyJson(AGY_GROUPS))).toEqual({
      groups: [
        {
          title: "Antigravity · Gemini Models",
          limits: [
            {
              label: "Weekly",
              usedPercent: 70,
              reset: { kind: "at", ms: Date.parse("2026-12-03T21:33:31Z") },
            },
            {
              label: "5-hour",
              usedPercent: 70,
              reset: { kind: "at", ms: Date.parse("2026-11-29T20:30:02Z") },
            },
          ],
        },
        {
          title: "Antigravity · Claude and GPT models",
          limits: [{ label: "5-hour", usedPercent: 0, reset: { kind: "unused" } }],
        },
      ],
    });
  });

  it("labels an unknown window by its bucket name and keeps malformed or missing resets visible", () => {
    const groups = [
      {
        name: "Other",
        buckets: [
          { name: "Daily Limit", window: "1d", remaining_fraction: 0.5, reset_time: "soon" },
          { remaining_fraction: 0.25 },
        ],
      },
    ];
    expect(parseAgy(agyJson(groups))).toEqual({
      groups: [
        {
          title: "Antigravity · Other",
          limits: [
            { label: "Daily Limit", usedPercent: 50, reset: { kind: "raw", text: "soon" } },
            { label: "", usedPercent: 75, reset: undefined },
          ],
        },
      ],
    });
  });

  it.each([
    ["non-JSON output", "not json"],
    ["no groups", agyJson([])],
    ["a nameless group", agyJson([{ buckets: [] }])],
    [
      "a fraction above one",
      agyJson([{ name: "G", buckets: [{ window: "5h", remaining_fraction: 1.5 }] }]),
    ],
    ["a missing fraction", agyJson([{ name: "G", buckets: [{ window: "5h" }] }])],
  ])("reports %s as unavailable", (_case, stdout) => {
    expect(parseAgy(stdout)).toMatchObject({
      title: "Antigravity",
      error: expect.any(String) as string,
    });
  });
});

describe("time display", () => {
  it("formats an instant in UTC with the weekday", () => {
    expect(formatUtc(Date.parse("2026-12-02T03:59:00Z"))).toBe("Wed 2 Dec, 03:59 UTC");
  });

  it.each([
    ["2026-12-01T22:09:00Z", "in 2d 3h"],
    ["2026-11-29T22:09:00Z", "in 3h 39m"],
    ["2026-11-29T18:45:30Z", "in 15m"],
    ["2026-11-29T18:15:00Z", "due now"],
  ])("counts down to %s as %s", (reset, expected) => {
    expect(countdown(Date.parse(reset), NOW)).toBe(expected);
  });
});

describe("usageSummary", () => {
  it("asks each CLI for quota and renders every group in UTC", async () => {
    const run = vi.fn((command: string) =>
      Promise.resolve(command === "claude" ? claudeJson(CLAUDE_USAGE) : agyJson(AGY_GROUPS)),
    );
    const text = await usageSummary(run, () => NOW);
    expect(run).toHaveBeenCalledWith("claude", ["-p", "/usage", "--output-format", "json"]);
    expect(run).toHaveBeenCalledWith("agy", ["-p", "/quota", "--output-format", "json"]);
    expect(text).toBe(
      [
        "📊 **Usage** · Sun 29 Nov, 18:30 UTC",
        "**Claude Code**\n" +
          "- Current session: ▰▰▱▱▱▱▱▱▱▱ **15%** used · resets Sun 29 Nov, 22:09 UTC (in 3h 39m)\n" +
          "- Current week (all models): ▰▰▰▰▱▱▱▱▱▱ **36%** used · resets Wed 2 Dec, 03:59 UTC (in 2d 9h)",
        "**Antigravity · Gemini Models**\n" +
          "- Weekly: ▰▰▰▰▰▰▰▱▱▱ **70%** used · resets Thu 3 Dec, 21:33 UTC (in 4d 3h)\n" +
          "- 5-hour: ▰▰▰▰▰▰▰▱▱▱ **70%** used · resets Sun 29 Nov, 20:30 UTC (in 2h 0m)",
        "**Antigravity · Claude and GPT models**\n- 5-hour: ▱▱▱▱▱▱▱▱▱▱ **0%** used · not used yet",
      ].join("\n\n"),
    );
  });

  it("still reports one provider when the other fails", async () => {
    const run = vi.fn((command: string) =>
      command === "claude"
        ? Promise.reject(new Error("claude timed out"))
        : Promise.resolve(agyJson(AGY_GROUPS)),
    );
    const text = await usageSummary(run, () => NOW);
    expect(text).toContain("**Claude Code**\n- ⚠️ Unavailable: claude timed out");
    expect(text).toContain("**Antigravity · Gemini Models**");
  });

  it("escapes Markdown in CLI-provided text and flags an unrecognised reset", async () => {
    const run = vi.fn((command: string) =>
      Promise.resolve(
        command === "claude"
          ? claudeJson("Current session: 5% used · resets *soon* (UTC)")
          : agyJson([
              {
                name: "Gemini_[beta]",
                buckets: [
                  { window: "5h", remaining_fraction: 1, reset_time: "1970-01-01T00:00:00Z" },
                ],
              },
            ]),
      ),
    );
    const text = await usageSummary(run, () => NOW);
    expect(text).toContain("resets \\*soon\\* (UTC) (time not recognised)");
    expect(text).toContain("**Antigravity · Gemini\\_\\[beta\\]**");
  });
});

describe("runCli", () => {
  it("stops a command that runs past its timeout", async () => {
    await expect(
      runCli(process.execPath, ["-e", "setTimeout(() => {}, 10_000)"], 200),
    ).rejects.toThrow(`${process.execPath} timed out`);
  });

  it("resolves the command's stdout", async () => {
    await expect(runCli(process.execPath, ["-e", "process.stdout.write('ok')"])).resolves.toBe(
      "ok",
    );
  });

  it("reports a missing command without running anything", async () => {
    await expect(runCli("battuta-missing-cli", [])).rejects.toThrow(
      "battuta-missing-cli is not installed or not on PATH",
    );
  });

  it("reports a failing command without its output", async () => {
    const failure = runCli(process.execPath, [
      "-e",
      "console.error('secret-token'); process.exit(3)",
    ]);
    await expect(failure).rejects.toThrow(`${process.execPath} exited with an error`);
    await expect(failure).rejects.not.toThrow("secret-token");
  });

  it("names a command that reports its own error on stdout, without the provider text", async () => {
    const failure = runCli(process.execPath, [
      "-e",
      "process.stdout.write(JSON.stringify({ status: 'ERROR', error: 'authentication failed or timed out' })); process.exit(1)",
    ]);
    await expect(failure).rejects.toThrow(`${process.execPath} reported an error`);
    await expect(failure).rejects.not.toThrow("authentication failed");
  });

  it("does not present a generic stdout ERROR as a sign-in problem", async () => {
    const failure = runCli(process.execPath, [
      "-e",
      "process.stdout.write(JSON.stringify({ status: 'ERROR', error: 'upstream unavailable' })); process.exit(1)",
    ]);
    await expect(failure).rejects.toThrow(`${process.execPath} reported an error`);
    await expect(failure).rejects.not.toThrow("sign-in");
    await expect(failure).rejects.not.toThrow("upstream unavailable");
  });

  it("reports a timeout as a timeout, not a CLI error, and keeps partial stdout hidden", async () => {
    const failure = runCli(
      process.execPath,
      [
        "-e",
        "process.stdout.write(JSON.stringify({ status: 'ERROR', error: 'partial-secret' })); setTimeout(() => {}, 10_000)",
      ],
      200,
    );
    await expect(failure).rejects.toThrow(`${process.execPath} timed out`);
    await expect(failure).rejects.not.toThrow("reported an error");
    await expect(failure).rejects.not.toThrow("partial-secret");
  });
});
