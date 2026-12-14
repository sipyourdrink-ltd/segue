import { expect, test } from "claude-code/testing";

const SUMMARY = "We changed the compaction hook in hooks/register.ts and validated the plugin. ".repeat(4).trim();
const CARD = ("## Next steps\n1. `claude plugin validate .`\n").repeat(6).trim();
const CARD_PATH = "/home/u/.claude/handoffs/2026-10-04-161207-01234567.md";

const MESSAGES = [
  { role: "user", text: "Improve the compaction hook", toolUses: [] },
  { role: "assistant", text: "Reading hooks/register.ts", toolUses: [] },
];

const answered = text => ({ isAnswered: true, text, usage: { input_tokens: 10, output_tokens: 5 } });

// The world beneath the plugin: what the model answers, what the machine says.
// A call on `$` is answered with { value }; an event (session.compact) with its result.
function world(on, reply, { git = true, disk = true, now = () => 0 } = {}) {
  const seen = { writes: [], prompts: [], runs: [], toasts: [], requests: [] };
  const ran = (exitCode, stdout) => ({ value: { exitCode, stdout, stderr: "", isStdoutTruncated: false, isStderrTruncated: false } });
  on("env.get", async () => ({ value: "/home/u" }));
  on("session.id", async () => ({ value: "0123456789abcdef" }));
  on("session.cwd", async () => ({ value: "/home/u/work" }));
  on("clock.now", async () => ({ value: now() }));
  on("ui.log", async () => ({ value: undefined }));
  on("ui.toast", async (_$, e) => { seen.toasts.push(e.text); return { value: undefined }; });
  on("process.run", async (_$, e) => {
    seen.runs.push(e.argv.join(" "));
    if (e.argv[0] === "date") return ran(0, "2026-10-04 161207 +0300\n");
    if (e.argv[0] === "sh") return ran(0, "custom census line\n");
    if (!git) return ran(128, "");
    return ran(0, e.argv.includes("status") ? "## main...origin/main [ahead 1]\n M a.ts\n" : "x\n");
  });
  on("fs.write", async (_$, e) => {
    if (!disk) return { deny: "read-only file system" };
    seen.writes.push(e);
    return { value: undefined };
  });
  on("model.complete", async (_$, e) => { seen.prompts.push(e.prompt); seen.requests.push(e); return { value: reply }; });
  on("session.compact", async () => ({ messages: [{ role: "user", text: "built-in summary", toolUses: [] }] }));
  return seen;
}

test("writes the handoff card before compacting and names it in the summary", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: MESSAGES });

  expect(seen.writes.length).toBe(1);
  expect(seen.writes[0].path).toBe(CARD_PATH);
  expect(seen.writes[0].text).toContain("## Next steps");
  expect(seen.writes[0].text).toContain("trigger: auto");
  expect(seen.writes[0].text).toMatch(/- transcript: ~\/.claude\/projects\/\*\/\S+\.jsonl/);
  expect(seen.prompts[0]).toContain("<census>\n$ git status --porcelain=v1 --branch\n## main...origin/main [ahead 1]");
  expect(r.messages.length).toBe(2);
  expect(r.messages[0].text).toContain(SUMMARY);
  expect(r.messages[0].text).toContain(CARD_PATH);
  expect(r.messages[0].text).toContain("Continue the work from it");
  expect(r.messages[0].text).not.toContain("<handoff>");
  expect(r.messages[1].text).toContain("standing request");
  expect(r.messages[1].text).toContain("Improve the compaction hook");
  expect(seen.prompts[0]).toContain("## Plan — every part of the user's standing request");
  expect(seen.toasts).toEqual([`handoff card: ${CARD_PATH}`]);
});

test("a card cut off by the output limit is still written", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}`));
  const r = await $.session.compact({ trigger: "manual", messages: MESSAGES });
  expect(seen.writes.length).toBe(1);
  expect(r.messages[0].text).toContain(CARD_PATH);
});

test("outside a git repository there is no census and the summary still stands", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>`), { git: false });
  const r = await $.session.compact({ trigger: "manual", messages: MESSAGES });
  expect(seen.prompts[0]).not.toContain("<census>");
  expect(seen.writes.length).toBe(1);
  expect(seen.writes[0].text).toContain("## Last messages at compaction");
  expect(r.messages[0].text).toContain(SUMMARY);
});

test("options: model, folder and census command are taken from userConfig",
  { options: { model: "sonnet", handoffDir: "/srv/cards", censusCommand: "make census" } }, async ($, on) => {
    const seen = world(on, answered(`<summary>${SUMMARY}</summary><handoff>${CARD}</handoff>`));
    const r = await $.session.compact({ trigger: "manual", messages: MESSAGES });
    expect(seen.runs).toContain("sh -c make census");
    expect(seen.prompts[0]).toContain("<census>\ncustom census line");
    expect(seen.writes[0].path).toBe("/srv/cards/2026-10-04-161207-01234567.md");
    expect(seen.writes[0].text).toContain("written by sonnet");
    expect(r.messages[0].text).toContain("(run `make census`)");
  });

test("by default the summary is written by Haiku at low effort", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary><handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  expect(seen.requests.length).toBe(1);
  expect(seen.requests[0].model).toBe("haiku");
  expect(seen.requests[0].effort).toBe("low");
});

test("options: effort is taken from userConfig",
  { options: { effort: "medium" } }, async ($, on) => {
    const seen = world(on, answered(`<summary>${SUMMARY}</summary>`));
    await $.session.compact({ trigger: "manual", messages: MESSAGES });
    expect(seen.requests[0].effort).toBe("medium");
  });

test("options: an effort outside the five levels falls back to low",
  { options: { effort: "turbo" } }, async ($, on) => {
    const seen = world(on, answered(`<summary>${SUMMARY}</summary>`));
    await $.session.compact({ trigger: "manual", messages: MESSAGES });
    expect(seen.requests[0].effort).toBe("low");
  });

test("a card that cannot be written leaves the summary without the pointer", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary><handoff>${CARD}</handoff>`), { disk: false });
  const r = await $.session.compact({ trigger: "auto", messages: MESSAGES });
  expect(seen.writes.length).toBe(0);
  expect(r.messages[0].text).toContain(SUMMARY);
  expect(r.messages[0].text).not.toContain("handoff card");
  expect(seen.toasts).toEqual(["summary written, no handoff card"]);
});

test("text after /compact reaches the summary and the card", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary><handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "manual", instructions: "keep the SQL migrations", messages: MESSAGES });
  expect(seen.prompts[0]).toContain("The user also asked: keep the SQL migrations");
  expect(seen.prompts[0]).toContain("the card's sections and line format stay as specified");
});

test("a reply without tags is read as the summary alone", async ($, on) => {
  const seen = world(on, answered(SUMMARY));
  const r = await $.session.compact({ trigger: "manual", messages: MESSAGES });
  expect(seen.writes.length).toBe(1);
  expect(seen.writes[0].text).not.toContain("## Next steps");
  expect(r.messages[0].text).toContain(SUMMARY);
});

test("a short summary falls back to the built-in one, which still names the card", async ($, on) => {
  const seen = world(on, answered(`<summary>too short</summary><handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: MESSAGES });
  expect(seen.writes.length).toBe(1);
  expect(r.messages[0].text).toBe("built-in summary");
  expect(r.messages[r.messages.length - 1].text).toContain(CARD_PATH);
  expect(seen.toasts).toEqual([`built-in summary used (short reply); handoff card: ${CARD_PATH}`]);
});

test("a failed model call leaves the compaction to the built-in summary, and the card is still written", async ($, on) => {
  const seen = world(on, { isAnswered: false, reason: "api-error", status: null, kind: "authentication_failed" });
  const r = await $.session.compact({ trigger: "auto", messages: MESSAGES });
  expect(seen.writes[0].text).toContain("written by segue (the model wrote no card)");
  expect(seen.writes[0].text).toContain("## Last messages at compaction");
  expect(r.messages.length).toBe(3);
  expect(r.messages[0].text).toBe("built-in summary");
  expect(r.messages[1].text).toContain("Improve the compaction hook");
  expect(r.messages[2].text).toContain(CARD_PATH);
});

test("a subagent's compaction is not touched", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary><handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", agentId: "a1", messages: MESSAGES });
  expect(seen.prompts.length).toBe(0);
  expect(seen.writes.length).toBe(0);
  expect(r.messages[0].text).toBe("built-in summary");
});

const AGENT_MESSAGES = [
  ...MESSAGES,
  { role: "assistant", text: "Two agents in the background", toolUses: [
    { tool_use_id: "toolu_1", tool: "Agent", agentId: "a1", input: { description: "Audit the parser", subagent_type: "Explore", prompt: "List every caller of parse() in src/." }, text: "launched" },
    { tool_use_id: "toolu_2", tool: "Agent", agentId: "a2", input: { description: "Fix the lint", prompt: "Run the linter and fix src/a.ts." }, text: "launched" },
  ] },
];

test("subagents still running at compaction land in the card with their exact prompts", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  on("agent.list", async () => ({ value: [
    { id: "a1", description: "Audit the parser", type: "Explore", status: "running" },
    { id: "a2", description: "Fix the lint", type: "general-purpose", status: "completed" },
  ] }));
  const r = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });

  expect(seen.writes[0].text).toContain("## Next steps");
  expect(seen.writes[0].text).toContain("## Subagents running at compaction");
  expect(seen.writes[0].text).toContain("### 1. Audit the parser · Explore · id a1");
  expect(seen.writes[0].text).toContain("List every caller of parse() in src/.");
  expect(seen.writes[0].text).not.toContain("Run the linter");
  expect(r.messages[0].text).toContain("1 subagent(s) were running at compaction");
});

test("the running subagents are saved even when the model writes no card", async ($, on) => {
  const seen = world(on, { isAnswered: false, reason: "timeout" });
  on("agent.list", async () => ({ value: [{ id: "a1", description: "Audit the parser", type: "Explore", status: "running" }] }));
  const r = await $.session.compact({ trigger: "manual", messages: AGENT_MESSAGES });

  expect(seen.writes.length).toBe(1);
  expect(seen.writes[0].text).toContain("List every caller of parse() in src/.");
  expect(r.messages[r.messages.length - 1].text).toContain("1 subagent(s) were running at compaction");
});

test("without an agent listing, only calls still waiting for an answer count as running", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  on("agent.list", async () => ({ deny: "not available" }));
  const waiting = [...MESSAGES, { role: "assistant", text: "", toolUses: [
    { tool_use_id: "toolu_3", tool: "Agent", input: { description: "Audit the parser", prompt: "List every caller of parse() in src/." } },
    { tool_use_id: "toolu_4", tool: "Agent", input: { description: "Fix the lint", prompt: "Run the linter and fix src/a.ts." }, text: "done", result: {} },
  ] }];
  const r = await $.session.compact({ trigger: "auto", messages: waiting });

  expect(seen.writes[0].text).toContain("List every caller of parse() in src/.");
  expect(seen.writes[0].text).not.toContain("Run the linter");
  expect(r.messages[0].text).toContain("1 subagent(s)");
});

// A conversation at a given fill, with one subagent of the main loop still running.
function nearLimit(on, percent, { running = true } = {}) {
  const state = { percent, running };
  on("session.usage", async () => ({ value: { startedAt: 0, context: { window: 200_000, percent: state.percent } } }));
  on("agent.list", async () => ({ value: [{ id: "a1", description: "Audit the parser", type: "Explore", status: state.running ? "running" : "completed" }] }));
  return state;
}

test("an automatic compaction is held while a subagent runs and the context has room", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  nearLimit(on, 91);
  const r = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });

  expect(r.skip).toContain("1 subagent(s) still running");
  expect(seen.prompts.length).toBe(0);
  expect(seen.writes.length).toBe(0);
  expect(seen.toasts).toEqual(["compaction held: 1 subagent(s) still running, context 91%"]);

  // Asked again while it still runs: held again, no second toast.
  const again = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });
  expect(again.skip).toContain("still running");
  expect(seen.toasts.length).toBe(1);
});

test("the hold ends when the context nears the limit: the compaction runs with the prompts in the card", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  nearLimit(on, 97);
  const r = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });

  expect(r.skip).toBeUndefined();
  expect(seen.writes[0].text).toContain("## Subagents running at compaction");
  expect(r.messages[0].text).toContain("1 subagent(s) were running at compaction");
});

test("the hold ends when the subagents have answered", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  nearLimit(on, 91, { running: false });
  const r = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });

  expect(r.skip).toBeUndefined();
  expect(seen.writes[0].text).not.toContain("## Subagents running at compaction");
  expect(r.messages[0].text).toContain(SUMMARY);
});

test("the hold is bounded in time", { options: { holdForAgentsMinutes: 0.001 } }, async ($, on) => {
  let t = 0;
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`), { now: () => (t += 1000) });
  nearLimit(on, 91);
  const first = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });
  expect(first.skip).toContain("still running");
  // A second later the hold has run out: the compaction goes ahead, prompts in the card.
  const r = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });

  expect(r.skip).toBeUndefined();
  expect(seen.writes[0].text).toContain("List every caller of parse() in src/.");
});

test("a hold of zero minutes never holds; an unknown fill is not held either", { options: { holdForAgentsMinutes: 0 } }, async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  nearLimit(on, 91);
  const r = await $.session.compact({ trigger: "auto", messages: AGENT_MESSAGES });
  expect(r.skip).toBeUndefined();
  expect(seen.writes.length).toBe(1);
});

test("/compact typed by the person is not held; the toast says what was running", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  nearLimit(on, 91);
  const r = await $.session.compact({ trigger: "manual", messages: AGENT_MESSAGES });

  expect(r.skip).toBeUndefined();
  expect(seen.toasts[0]).toContain("1 subagent(s) were running: prompts in the card");
});

test("a subagent is refused near the limit, with the way out; allowed with room, in a subagent's loop, or with the guard off", async ($, on) => {
  on("tool.call", async () => ({ result: { agentId: "a9" }, text: "launched" }));
  const fill = nearLimit(on, 92);
  const input = { description: "Audit the parser", prompt: "List every caller of parse() in src/." };

  const refused = await $.tool.call({ tool: "Agent", input });
  expect(refused.deny).toContain("context is at 92% (guard at 90%)");
  expect(refused.deny).toContain("Compact or hand off first");

  const inner = await $.tool.call({ tool: "Agent", input, agentId: "a1" });
  expect(inner.deny).toBeUndefined();

  const other = await $.tool.call({ tool: "Read", input: { file_path: "/x" } });
  expect(other.deny).toBeUndefined();

  fill.percent = 40;
  const allowed = await $.tool.call({ tool: "Agent", input });
  expect(allowed.deny).toBeUndefined();
  expect(allowed.text).toBe("launched");
});

test("the guard can be turned off", { options: { agentGuardPercent: 0 } }, async ($, on) => {
  on("tool.call", async () => ({ result: { agentId: "a9" }, text: "launched" }));
  nearLimit(on, 99);
  const r = await $.tool.call({ tool: "Agent", input: { description: "x", prompt: "y" } });
  expect(r.deny).toBeUndefined();
});

const TODO_MESSAGES = [
  ...MESSAGES,
  { role: "assistant", text: "", toolUses: [
    { tool_use_id: "toolu_t1", tool: "TodoWrite", input: { todos: [
      { content: "Audit the parser", activeForm: "Auditing the parser", status: "completed" },
      { content: "Fix the lint rule", activeForm: "Fixing the lint rule", status: "in_progress" },
      { content: "Ship the release", activeForm: "Shipping the release", status: "pending" },
    ] } },
  ] },
];

test("the latest TodoWrite is captured verbatim in the card, with counts and markers", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: TODO_MESSAGES });
  expect(seen.writes[0].text).toContain("## Task tracker at compaction");
  expect(seen.writes[0].text).toContain("Open 2 · done 1");
  expect(seen.writes[0].text).toContain("- [x] Audit the parser");
  expect(seen.writes[0].text).toContain("- [⏳] Fixing the lint rule");
  expect(seen.writes[0].text).toContain("- [ ] Ship the release");
  // The todos reach the summarizer too, as a block it must preserve.
  expect(seen.prompts[0]).toContain("<todos>");
  expect(seen.prompts[0]).toContain("Audit the parser");
  // And the pointer tells the next session the tracker is authoritative.
  expect(r.messages[0].text).toContain("Task tracker at compaction");
});

test("todos are still saved when the model's reply is unusable", async ($, on) => {
  const seen = world(on, { isAnswered: false, reason: "timeout" });
  const r = await $.session.compact({ trigger: "manual", messages: TODO_MESSAGES });
  expect(seen.writes.length).toBe(1);
  expect(seen.writes[0].text).toContain("## Task tracker at compaction");
  expect(seen.writes[0].text).toContain("Ship the release");
  // The pointer attached after the built-in summary still names the tracker.
  expect(r.messages[r.messages.length - 1].text).toContain("Task tracker at compaction");
});

// A world where $.env.get returns distinct values per name and $.fs.exists is
// stubbed by directory. Used to exercise the data-dir-gated writes.
function worldWithEnv(on, reply, envMap, existsMap, extra = {}) {
  const seen = { writes: [], reads: {}, toasts: [], logs: [], modelCalls: 0 };
  const ran = (exitCode, stdout) => ({ value: { exitCode, stdout, stderr: "", isStdoutTruncated: false, isStderrTruncated: false } });
  on("env.get", async (_$, e) => ({ value: envMap[e.name] !== undefined ? envMap[e.name] : "" }));
  on("session.id", async () => ({ value: extra.sessionId || "0123456789abcdef" }));
  on("session.cwd", async () => ({ value: "/home/u/work" }));
  on("clock.now", async () => ({ value: 0 }));
  on("ui.log", async (_$, e) => { seen.logs.push(e.text); return { value: undefined }; });
  on("ui.toast", async (_$, e) => { seen.toasts.push(e.text); return { value: undefined }; });
  on("process.run", async (_$, e) => {
    if (e.argv[0] === "date") return ran(0, "2026-10-04 161207 +0300\n");
    return ran(0, "## main\n");
  });
  on("fs.exists", async (_$, e) => ({ value: Boolean(existsMap[e.path]) }));
  if (extra.fsRead) on("fs.read", extra.fsRead);
  else on("fs.read", async (_$, e) => {
    if (seen.reads[e.path] === undefined) return { deny: "not found" };
    return { value: seen.reads[e.path] };
  });
  if (extra.fsList) on("fs.list", extra.fsList);
  if (extra.fsStat) on("fs.stat", extra.fsStat);
  on("fs.write", async (_$, e) => {
    seen.writes.push(e);
    seen.reads[e.path] = e.text;
    return { value: undefined };
  });
  on("model.complete", async () => { seen.modelCalls += 1; return { value: reply }; });
  on("session.compact", async () => ({ messages: [{ role: "user", text: "built-in summary", toolUses: [] }] }));
  return seen;
}

test("the summary is persisted alongside the card and the card is indexed, when the plugin data dir exists", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u", CLAUDE_PLUGIN_DATA: "/home/u/.local/share/segue", CLAUDE_CODE_ENTRYPOINT: "cli" },
    { "/home/u/.local/share/segue": true });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const paths = seen.writes.map(w => w.path);
  expect(paths).toContain("/home/u/.claude/handoffs/2026-10-04-161207-01234567.md");
  expect(paths).toContain("/home/u/.claude/handoffs/2026-10-04-161207-01234567.summary.md");
  expect(paths).toContain("/home/u/.local/share/segue/cards.jsonl");
  const idx = seen.writes.find(w => w.path.endsWith("cards.jsonl"));
  expect(idx.text).toContain("\"card\":\"/home/u/.claude/handoffs/2026-10-04-161207-01234567.md\"");
  expect(idx.text).toContain("\"trigger\":\"auto\"");
  // The log carries the host label when CLAUDE_CODE_ENTRYPOINT is set.
  expect(seen.logs.some(l => l.includes("[cli]"))).toBe(true);
});

test("when the data dir does not exist, neither the summary file nor the index is written", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, {});
  await $.session.compact({ trigger: "manual", messages: MESSAGES });
  const paths = seen.writes.map(w => w.path);
  // The card itself is still written to the default handoff dir.
  expect(paths).toContain("/home/u/.claude/handoffs/2026-10-04-161207-01234567.md");
  // But the summary sibling and the index are skipped.
  expect(paths.some(p => p.endsWith(".summary.md"))).toBe(false);
  expect(paths.some(p => p.endsWith("cards.jsonl"))).toBe(false);
});

test("a .claude/ pointer file is written when the cwd has one", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/work/.claude": true });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const pointer = seen.writes.find(w => w.path === "/home/u/work/.claude/handoff-current.md");
  expect(pointer).toBeDefined();
  expect(pointer.text).toContain("2026-10-04-161207-01234567.md");
  expect(pointer.text).toContain("Read that file first");
});

test("disk task ledger is read when the transcript carries no TodoWrite", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/.claude/tasks": true },
    {
      fsList: async (_$, e) => {
        if (e.path === "/home/u/.claude/tasks") return { value: ["list-1"] };
        if (e.path === "/home/u/.claude/tasks/list-1") return { value: ["t1.json", "t2.json", "readme.txt"] };
        return { value: [] };
      },
      fsStat: async (_$, e) => ({ value: { mtimeMs: e.path.endsWith("list-1") ? 1000 : 0 } }),
      fsRead: async (_$, e) => {
        if (e.path.endsWith("t1.json")) return { value: JSON.stringify({ content: "Ship v0.7.0", status: "in_progress", activeForm: "Shipping v0.7.0" }) };
        if (e.path.endsWith("t2.json")) return { value: JSON.stringify({ content: "Write docs", status: "pending" }) };
        return { deny: "not found" };
      },
    });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const card = seen.writes.find(w => w.path.endsWith("01234567.md"));
  expect(card.text).toContain("## Task tracker at compaction");
  expect(card.text).toContain("Shipping v0.7.0");
  expect(card.text).toContain("Write docs");
});

// The last three user and agent messages count; an older pair before them must not be kept.
const RECENT = [
  { role: "user", text: "FIRST-USER-MESSAGE-OLD", toolUses: [] },
  { role: "assistant", text: "old agent reply", toolUses: [] },
  { role: "user", text: "Где падает?", toolUses: [] },
  { role: "assistant", text: "В тестах хуков", toolUses: [] },
  { role: "user", text: "Сначала ответь, что сломалось", toolUses: [] },
  { role: "assistant", text: "Смотрю hooks/register.ts", toolUses: [] },
  { role: "user", text: "А теперь почини тесты", toolUses: [] },
  { role: "assistant", text: "Нужен ответ: ветка A или ветка B?", toolUses: [] },
];

test("the card keeps the last three user and agent messages verbatim, oldest first", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: RECENT });
  const text = seen.writes[0].text;
  expect(text).toContain("## Last messages at compaction");
  expect(text).toContain("Сначала ответь, что сломалось");
  expect(text).toContain("Нужен ответ: ветка A или ветка B?");
  expect(text).not.toContain("FIRST-USER-MESSAGE-OLD");
  expect(text).not.toContain("old agent reply");
  expect(text.indexOf("Сначала ответь")).toBeLessThan(text.indexOf("А теперь почини"));
});

test("a long message is cut in the middle, keeping its beginning and its end", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const long = `BEGIN ${"filler ".repeat(700)} END-OF-THE-QUESTION?`;
  await $.session.compact({ trigger: "auto", messages: [{ role: "user", text: long, toolUses: [] }] });
  const text = seen.writes[0].text;
  expect(text).toContain("BEGIN filler");
  expect(text).toContain("END-OF-THE-QUESTION?");
  expect(text).toContain("chars cut");
  expect(text).not.toContain("filler ".repeat(500));
});

test("the card records the user's language from their recent words", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [
    { role: "user", text: "Почини хук compaction, пожалуйста", toolUses: [] },
    { role: "assistant", text: "Смотрю", toolUses: [] },
    { role: "user", text: "проверь fix для register.ts", toolUses: [] },
  ] });
  expect(seen.writes[0].text).toContain("- user language: ru");
});

test("an English conversation is recorded as en", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [
    { role: "user", text: "Fix the compaction hook, then run the tests", toolUses: [] },
    { role: "assistant", text: "Reading hooks/register.ts", toolUses: [] },
  ] });
  expect(seen.writes[0].text).toContain("- user language: en");
});

const BACKGROUND = [
  { role: "user", text: "Запусти сборку в фоне", toolUses: [] },
  { role: "assistant", text: "Запускаю две задачи", toolUses: [
    { tool_use_id: "toolu_5", tool: "Bash", input: { command: "make bundle", description: "Build the bundle", run_in_background: true }, text: "Command running in background with ID: bg111aaa. Output is being written to: /tmp/claude-1000/-home-u/s1/tasks/bg111aaa.output. You will be notified when it completes." },
    { tool_use_id: "toolu_6", tool: "Bash", input: { command: "sleep 600", description: "Wait for the mirror", run_in_background: true }, text: "Command running in background with ID: bg222bbb. Output is being written to: /tmp/claude-1000/-home-u/s1/tasks/bg222bbb.output. You will be notified when it completes." },
  ] },
  { role: "user", text: "<task-notification>\n<task-id>bg111aaa</task-id>\n<status>completed</status>\n<summary>Background command \"Build the bundle\" completed (exit code 0)</summary>\n</task-notification>", toolUses: [] },
];

test("background Bash tasks are listed with their output file; a finished one shows its notice", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: BACKGROUND });
  const text = seen.writes[0].text;
  expect(text).toContain("## Background tasks at compaction");
  expect(text).toContain("- ✅ bg111aaa · Build the bundle · Background command \"Build the bundle\" completed (exit code 0) · output /tmp/claude-1000/-home-u/s1/tasks/bg111aaa.output");
  expect(text).toContain("- ⏳ bg222bbb · Wait for the mirror · no completion notice · output /tmp/claude-1000/-home-u/s1/tasks/bg222bbb.output");
});

test("secrets typed in the recent messages are masked before the card is written", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [
    { role: "user", text: "токен ghp_abcdefghijklmnopqrstuvwxyz0123456789 и password: hunter2", toolUses: [] },
    { role: "assistant", text: "ок", toolUses: [] },
  ] });
  const text = seen.writes[0].text;
  expect(text).not.toContain("ghp_abcdef");
  expect(text).not.toContain("hunter2");
  expect(text).toContain("[redacted]");
});

test("a multi-line Bash command is written as one list line", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [
    { role: "user", text: "Собери", toolUses: [] },
    { role: "assistant", text: "Запускаю", toolUses: [
      { tool_use_id: "toolu_7", tool: "Bash", input: { command: "make bundle\n  && make test", run_in_background: true }, text: "Command running in background with ID: bg333ccc. Output is being written to: /private/tmp/x/tasks/bg333ccc.output. You will be notified when it completes." },
    ] },
  ] });
  expect(seen.writes[0].text).toContain("- ⏳ bg333ccc · make bundle && make test · no completion notice · output /private/tmp/x/tasks/bg333ccc.output");
});

test("a code fence inside a message does not end the card's block early", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [
    { role: "user", text: "look:\n```js\nconst a = 1;\n```\nend", toolUses: [] },
  ] });
  expect(seen.writes[0].text).toContain("````text\nlook:\n```js\nconst a = 1;\n```\nend\n````");
});

test("a summary that mentions the tags does not open the card early", async ($, on) => {
  const summary = `We discussed how the hook splits the reply into <summary> and <handoff>. ${SUMMARY}`;
  const seen = world(on, answered(`<summary>${summary}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: MESSAGES });
  expect(seen.writes[0].text).not.toContain("</summary>");
  expect(seen.writes[0].text).toContain("## Next steps\n1.");
  expect(r.messages[0].text).toContain("splits the reply into <summary> and <handoff>.");
});

const REQUEST = "Please refactor the parser, add tests for every branch, update the README, bump the version and push the tag.";
const REQUEST_MESSAGES = [
  { role: "user", text: REQUEST, toolUses: [] },
  { role: "assistant", text: "Starting with the parser.", toolUses: [] },
  { role: "user", text: "<task-notification>\n<task-id>bg1</task-id>\n<status>completed</status>\n<summary>Background command \"lint\" completed (exit code 0)</summary>\n</task-notification>", toolUses: [] },
  { role: "user", text: "[SYSTEM NOTIFICATION - NOT USER INPUT]\nThis is an automated background-task event.\n\n<task-notification>\n<task-id>bg2</task-id>\n<status>completed</status>\n</task-notification>", toolUses: [] },
  { role: "user", text: "yes, go on", toolUses: [] },
  { role: "assistant", text: "Parser done, on to the tests.", toolUses: [] },
];

test("the standing request is the user's last substantive message, saved once and re-issued after the summary", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: REQUEST_MESSAGES });
  const card = seen.writes[0].text;
  expect(card).not.toContain("## Standing request");
  expect(card.split(REQUEST).length).toBe(2);
  expect(card).toContain("### User (standing request)\n");
  expect(card).toContain("yes, go on");
  expect(card).not.toContain("task-notification");
  expect(card).not.toContain("SYSTEM NOTIFICATION");
  expect(r.messages.length).toBe(2);
  expect(r.messages[1].role).toBe("user");
  expect(r.messages[1].text).toContain(REQUEST);
  expect(r.messages[0].text).toContain('"Plan" lists every part');
});

test("a request that is the trailing message is kept once, by identity", async ($, on) => {
  const messages = [...MESSAGES, { role: "user", text: REQUEST, toolUses: [] }];
  world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages });
  expect(r.messages.length).toBe(2);
  expect(r.messages[1]).toEqual(messages[messages.length - 1]);
});

test("a request older than the tail gets its own section", async ($, on) => {
  const filler = Array.from({ length: 4 }, (_, i) => [
    { role: "user", text: `ok ${i}`, toolUses: [] },
    { role: "assistant", text: `step ${i} done`, toolUses: [] },
  ]).flat();
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [REQUEST_MESSAGES[0], ...filler] });
  const card = seen.writes[0].text;
  expect(card).toContain("## Standing request\n");
  expect(card.split(REQUEST).length).toBe(2);
  expect(card).not.toContain("### User (standing request)");
});

// A Workflow started in the background answers with its names, as the launch result has them.
const WF_DIR = "/home/u/.claude/projects/-home-u-work/s1/subagents/workflows/wf_06936700-e70";
const WF_SCRIPT = "/home/u/.claude/projects/-home-u-work/s1/workflows/scripts/benefits-audit-wf_06936700-e70.js";
const WF_TERMINAL = "/home/u/.claude/projects/-home-u-work/s1/workflows/wf_06936700-e70.json";
const WORKFLOW = [
  { role: "user", text: "Run the benefits audit as a workflow in the background", toolUses: [] },
  { role: "assistant", text: "Started", toolUses: [
    { tool_use_id: "toolu_8", tool: "Workflow", input: { scriptPath: WF_SCRIPT },
      text: `Workflow launched in background. Task ID: w4wlkhzl6 · Transcript dir: ${WF_DIR} · Script file: ${WF_SCRIPT}` },
  ] },
];

test("a Workflow running in the background lands in the card with its task and run ids and a resume hint", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: WORKFLOW });
  const text = seen.writes[0].text;
  expect(text).toContain("## Subagents running at compaction");
  expect(text).toContain("### 1. Workflow run · task w4wlkhzl6 · run wf_06936700-e70");
  expect(text).toContain(`- journal: ${WF_DIR}/journal.jsonl; ended when ${WF_TERMINAL} exists`);
  expect(text).toContain(`\`Workflow {scriptPath: "${WF_SCRIPT}", resumeFromRunId: "wf_06936700-e70"}\``);
  expect(text).toContain("do not relaunch them");
  expect(text).not.toContain("relaunch the unfinished ones");
  expect(r.messages[0].text).toContain("1 workflow run(s) were running at compaction");
  expect(r.messages[0].text).not.toContain("subagent(s) were running");
});

test("the launch result with newlines and a summary line is read the same way", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [WORKFLOW[0], { role: "assistant", text: "Started", toolUses: [
    { tool_use_id: "toolu_9", tool: "Workflow", input: {},
      text: `Workflow launched in background. Task ID: w4wlkhzl6\nSummary: Audit of benefits, with sources\nTranscript dir: ${WF_DIR}\nScript file: ${WF_SCRIPT}\n(Edit this file and re-invoke Workflow)` },
  ] }] });
  expect(seen.writes[0].text).toContain("### 1. Workflow Audit of benefits, with sources · task w4wlkhzl6 · run wf_06936700-e70");
});

test("a Workflow launch result without its names is listed with the ids unknown, not dropped", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [WORKFLOW[0], { role: "assistant", text: "Started", toolUses: [
    { tool_use_id: "toolu_10", tool: "Workflow", input: {}, text: "Workflow launched in background." },
  ] }] });
  const text = seen.writes[0].text;
  expect(text).toContain("### 1. Workflow run · task id unknown · run id unknown");
  expect(text).toContain("- resume only if it stopped: id unknown");
});

test("a Workflow whose notice came back or whose terminal record exists is not in flight", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  on("fs.exists", async (_$, e) => ({ value: e.path === WF_TERMINAL }));
  await $.session.compact({ trigger: "auto", messages: WORKFLOW });
  expect(seen.writes[0].text).not.toContain("## Subagents running at compaction");
});

test("a Workflow closed by its task notification is not in flight", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [...WORKFLOW,
    { role: "user", text: "<task-notification>\n<task-id>w4wlkhzl6</task-id>\n<status>completed</status>\n</task-notification>", toolUses: [] }] });
  expect(seen.writes[0].text).not.toContain("## Subagents running at compaction");
});

test("an automatic compaction is not held for a Workflow run alone", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  on("session.usage", async () => ({ value: { startedAt: 0, context: { window: 200_000, percent: 91 } } }));
  on("agent.list", async () => ({ value: [] }));
  const r = await $.session.compact({ trigger: "auto", messages: WORKFLOW });
  expect(r.skip).toBeUndefined();
  expect(seen.writes.length).toBe(1);
});

test("the In flight line takes a pid, a task id or a run id, and the slot is omitted when there is none", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  expect(seen.prompts[0]).toContain("<pid n | task <id> | run <wf_id>>");
  expect(seen.prompts[0]).toContain("omit the slot rather than write that it is missing");
  expect(seen.prompts[0]).not.toContain("— pid <n> ·");
});

test("a background task with no notice in the messages but an idle output is reported as idle, not as missing", async ($, on) => {
  const NOW = 1_800_000_000_000;
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`), { now: () => NOW });
  on("fs.stat", async (_$, e) => e.path.endsWith("bg222bbb.output")
    ? { value: { kind: "file", size: 2048, mtimeMs: NOW - 15 * 60_000, isLink: false } }
    : { deny: "not found" });
  await $.session.compact({ trigger: "auto", messages: BACKGROUND });
  const text = seen.writes[0].text;
  expect(text).toMatch(/- ⏳ bg222bbb · Wait for the mirror · output idle 15m, read it · output \S+\/tasks\/bg222bbb\.output/);
  expect(text).toContain("- ✅ bg111aaa · Build the bundle");
});

test("a fresh or empty background output keeps the no-notice line", async ($, on) => {
  const NOW = 1_800_000_000_000;
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`), { now: () => NOW });
  on("fs.stat", async () => ({ value: { kind: "file", size: 0, mtimeMs: NOW - 15 * 60_000, isLink: false } }));
  await $.session.compact({ trigger: "auto", messages: BACKGROUND });
  expect(seen.writes[0].text).toContain("- ⏳ bg222bbb · Wait for the mirror · no completion notice · output");
});

test("project pointer writes a session-scoped file alongside handoff-current.md", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/work/.claude": true });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const sidPtr = seen.writes.find(w => w.path === "/home/u/work/.claude/handoff-01234567.md");
  const curPtr = seen.writes.find(w => w.path === "/home/u/work/.claude/handoff-current.md");
  expect(sidPtr).toBeDefined();
  expect(curPtr).toBeDefined();
  expect(sidPtr.text).toContain("- session: 0123456789abcdef");
  expect(curPtr.text).toContain("- session: 0123456789abcdef");
});

test("disk task ledger prefers the current session UUID and ignores other sessions' UUID directories", async ($, on) => {
  const OTHER_UUID = "11111111-2222-3333-4444-555555555555";
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/.claude/tasks": true },
    {
      fsList: async (_$, e) => {
        if (e.path === "/home/u/.claude/tasks") return { value: [OTHER_UUID] };
        if (e.path === `/home/u/.claude/tasks/${OTHER_UUID}`) return { value: ["t1.json"] };
        return { value: [] };
      },
      fsRead: async () => ({ value: JSON.stringify({ content: "Other session secret task", status: "in_progress" }) }),
    });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const card = seen.writes.find(w => w.path.endsWith("01234567.md"));
  expect(card.text).not.toContain("Other session secret task");
});

test("disk task ledger reads the matching session UUID directory when present", async ($, on) => {
  const OWN_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
  const OTHER_UUID = "11111111-2222-3333-4444-555555555555";
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/.claude/tasks": true },
    {
      sessionId: OWN_UUID,
      fsList: async (_$, e) => {
        if (e.path === "/home/u/.claude/tasks") return { value: [OTHER_UUID, OWN_UUID] };
        if (e.path === `/home/u/.claude/tasks/${OWN_UUID}`) return { value: ["t1.json"] };
        return { value: [] };
      },
      fsRead: async (_$, e) => e.path.includes(OWN_UUID)
        ? { value: JSON.stringify({ content: "Own session task", status: "in_progress" }) }
        : { value: JSON.stringify({ content: "Other session task", status: "pending" }) },
    });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const card = seen.writes.find(w => w.path.endsWith("aaaaaaaa.md"));
  expect(card.text).toContain("Own session task");
  expect(card.text).not.toContain("Other session task");
});

test("precompute skips project pointer updates and deduplicates repeated identical precompute calls", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/work/.claude": true });
  const r1 = await $.session.compact({ trigger: "precompute", messages: MESSAGES });
  const r2 = await $.session.compact({ trigger: "precompute", messages: MESSAGES });
  expect(seen.modelCalls).toBe(1);
  expect(r2).toEqual(r1);
  expect(seen.toasts.length).toBe(0);
  expect(seen.writes.some(w => w.path.includes("handoff-current.md") || w.path.includes("handoff-01234567.md"))).toBe(false);
});

test("consecutive compaction unwraps a re-issued standing request without double-wrapping", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const first = await $.session.compact({ trigger: "auto", messages: REQUEST_MESSAGES });
  const secondMessages = [
    ...first.messages,
    { role: "assistant", text: "Continued working on the tests.", toolUses: [] },
    { role: "user", text: "go on", toolUses: [] },
    { role: "assistant", text: "Finished two more tests.", toolUses: [] },
  ];
  const second = await $.session.compact({ trigger: "auto", messages: secondMessages });
  const reissued = second.messages[1].text;
  expect(reissued).toContain(REQUEST);
  expect(reissued.split("The user's standing request, verbatim as sent before the compaction.").length).toBe(2);
  expect(reissued).not.toContain("This session is being continued");
});

test("a Hebrew conversation is recorded as he", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  await $.session.compact({ trigger: "auto", messages: [
    { role: "user", text: "בדוק בבקשה את הקובץ ותתקן את הבעיה בקוד", toolUses: [] },
    { role: "assistant", text: "בודק את hooks/register.ts", toolUses: [] },
  ] });
  expect(seen.writes[0].text).toContain("- user language: he");
});

test("recent engine messages with handles are preserved verbatim after the summary on tool-pair boundaries", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const longWithHandles = [
    { handle: "h0", role: "user", text: REQUEST, toolUses: [] },
    { handle: "h1", role: "assistant", text: "Step 1", toolUses: [] },
    { handle: "h2", role: "user", text: "next", toolUses: [] },
    { handle: "h3", role: "assistant", text: "Step 2", toolUses: [] },
    { handle: "h4", role: "user", text: "check file", toolUses: [] },
    { handle: "h5", role: "assistant", text: "Reading", toolUses: [{ tool_use_id: "t1", tool: "Read", input: { file_path: "a.ts" } }] },
    { handle: "h6", role: "user", text: "", toolUses: [], toolResults: [{ tool_use_id: "t1", text: "file body" }] },
    { handle: "h7", role: "assistant", text: "Found the bug in a.ts", toolUses: [] },
  ];
  const r = await $.session.compact({ trigger: "auto", messages: longWithHandles });
  expect(r.messages[0].text).toContain("most recent messages from before compaction, kept verbatim");
  // Summary + reissued standing request + preserved tail (h4..h7, 4 messages, clean boundary).
  expect(r.messages.length).toBe(6);
  expect(r.messages[2]).toEqual(longWithHandles[4]);
  expect(r.messages[5]).toEqual(longWithHandles[7]);
  expect(seen.writes.length).toBe(1);
});

test("preserveTailMessages: 0 disables verbatim tail preservation", { options: { preserveTailMessages: 0 } }, async ($, on) => {
  world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const longWithHandles = [
    { handle: "h0", role: "user", text: REQUEST, toolUses: [] },
    { handle: "h1", role: "assistant", text: "Step 1", toolUses: [] },
    { handle: "h2", role: "user", text: "next", toolUses: [] },
    { handle: "h3", role: "assistant", text: "Step 2", toolUses: [] },
    { handle: "h4", role: "user", text: "ok", toolUses: [] },
    { handle: "h5", role: "assistant", text: "Done", toolUses: [] },
  ];
  const r = await $.session.compact({ trigger: "auto", messages: longWithHandles });
  expect(r.messages.length).toBe(2);
  expect(r.messages[0].text).not.toContain("kept verbatim");
});

test("falls back to ~/.claude/plugins/data/segue-sipyourdrink when CLAUDE_PLUGIN_DATA is unset and dir exists", async ($, on) => {
  const seen = worldWithEnv(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`),
    { HOME: "/home/u" }, { "/home/u/.claude/plugins/data/segue-sipyourdrink": true });
  await $.session.compact({ trigger: "auto", messages: MESSAGES });
  const paths = seen.writes.map(w => w.path);
  expect(paths).toContain("/home/u/.claude/handoffs/2026-10-04-161207-01234567.summary.md");
  expect(paths).toContain("/home/u/.claude/plugins/data/segue-sipyourdrink/cards.jsonl");
});

test("preserved tail never starts on an orphaned toolResults turn", { options: { preserveTailMessages: 2 } }, async ($, on) => {
  world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const msgs = [
    { handle: "h0", role: "user", text: REQUEST, toolUses: [] },
    { handle: "h1", role: "assistant", text: "Step 1", toolUses: [] },
    { handle: "h2", role: "user", text: "check", toolUses: [] },
    { handle: "h3", role: "assistant", text: "Reading", toolUses: [{ tool_use_id: "t1", tool: "Read", input: { file_path: "a.ts" } }] },
    { handle: "h4", role: "user", text: "", toolUses: [], toolResults: [{ tool_use_id: "t1", text: "file body" }] },
    { handle: "h5", role: "assistant", text: "Done", toolUses: [] },
  ];
  const r = await $.session.compact({ trigger: "auto", messages: msgs });
  // Stepping back from h4 (toolResults) includes its matching h3 (assistant toolUses).
  expect(r.messages[2]).toEqual(msgs[3]);
  expect(r.messages[3]).toEqual(msgs[4]);
  expect(r.messages[4]).toEqual(msgs[5]);
});

// A session resumed by the compaction keeps some messages verbatim after the summary. The card puts their
// text last and the pointer names how many lines come before it.
const LONG_REQUEST = REQUEST + " " + "Keep the public API as it is and note every renamed symbol in the changelog. ".repeat(3).trim();
const readLimit = text => { const m = text.match(/Read only its first (\d+) lines \(Read with limit \1\)/); return m ? Number(m[1]) : 0; };

test("a message kept after the summary moves to the card's closing section and the pointer stops before it", async ($, on) => {
  const messages = [
    { role: "user", text: LONG_REQUEST, toolUses: [] },
    { role: "assistant", text: "Parser refactored; the tests for the error branch are next.", toolUses: [] },
  ];
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages });
  const card = seen.writes[0].text;
  const lines = card.split("\n");
  const n = readLimit(r.messages[0].text);
  expect(n > 0).toBe(true);
  // The re-issued request is in the context; the card holds it once, past the limit.
  expect(r.messages[1].text).toContain(LONG_REQUEST);
  expect(card.split(LONG_REQUEST).length).toBe(2);
  expect(lines[n]).toBe("");
  expect(lines[n + 1]).toBe("## Kept verbatim after compaction");
  const head = lines.slice(0, n).join("\n");
  expect(head).not.toContain(LONG_REQUEST);
  // What the resumed session does not have stays inside the limit: the agent's message, the language, the stub.
  expect(head).toContain("Parser refactored; the tests for the error branch are next.");
  expect(head).toContain("- user language: en");
  expect(head).toContain('### User (standing request)\nVerbatim under "Kept verbatim after compaction" at the end of this card.');
  expect(head).toContain("## Next steps");
});

test("a short kept message stays where it is and the whole card is read", async ($, on) => {
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: REQUEST_MESSAGES });
  expect(readLimit(r.messages[0].text)).toBe(0);
  expect(r.messages[0].text).toContain("read that file first");
  expect(seen.writes[0].text).not.toContain("## Kept verbatim after compaction");
  expect(seen.writes[0].text).toContain("### User (standing request)\n```text\n" + REQUEST);
});

test("with the built-in summary nothing is known to be kept: the card stays in one piece", async ($, on) => {
  const messages = [
    { role: "user", text: LONG_REQUEST, toolUses: [] },
    { role: "assistant", text: "Parser refactored.", toolUses: [] },
  ];
  const seen = world(on, answered(`<summary>short</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages });
  const card = seen.writes[0].text;
  expect(card).not.toContain("## Kept verbatim after compaction");
  expect(card).toContain("### User (standing request)\n```text\n" + LONG_REQUEST);
  expect(r.messages[0].text).toBe("built-in summary");
  expect(readLimit(r.messages[r.messages.length - 1].text)).toBe(0);
});

test("a preserved agent message is not read twice, an older one stays inside the limit", async ($, on) => {
  const reply = "The bug is in a.ts: the tokenizer drops the last token when the input ends without a newline. ".repeat(3).trim();
  const messages = [
    { handle: "h0", role: "user", text: REQUEST, toolUses: [] },
    { handle: "h1", role: "assistant", text: "Step 1 is done and committed.", toolUses: [] },
    { handle: "h2", role: "user", text: "next", toolUses: [] },
    { handle: "h3", role: "assistant", text: "Step 2 is done and committed.", toolUses: [] },
    { handle: "h4", role: "user", text: "check file", toolUses: [] },
    { handle: "h5", role: "assistant", text: "Reading", toolUses: [{ tool_use_id: "t1", tool: "Read", input: { file_path: "a.ts" } }] },
    { handle: "h6", role: "user", text: "", toolUses: [], toolResults: [{ tool_use_id: "t1", text: "file body" }] },
    { handle: "h7", role: "assistant", text: reply, toolUses: [] },
  ];
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages });
  const card = seen.writes[0].text;
  const n = readLimit(r.messages[0].text);
  expect(n > 0).toBe(true);
  expect(r.messages[r.messages.length - 1].text).toBe(reply);
  const head = card.split("\n").slice(0, n).join("\n");
  expect(head).not.toContain(reply);
  expect(head).toContain("Step 2 is done and committed.");
  expect(card.split(reply).length).toBe(2);
});

test("a long request older than the tail closes the card and is skipped on resume", async ($, on) => {
  const filler = Array.from({ length: 4 }, (_, i) => [
    { role: "user", text: `ok ${i}`, toolUses: [] },
    { role: "assistant", text: `step ${i} done`, toolUses: [] },
  ]).flat();
  const seen = world(on, answered(`<summary>${SUMMARY}</summary>\n<handoff>${CARD}</handoff>`));
  const r = await $.session.compact({ trigger: "auto", messages: [{ role: "user", text: LONG_REQUEST, toolUses: [] }, ...filler] });
  const lines = seen.writes[0].text.split("\n");
  const n = readLimit(r.messages[0].text);
  expect(n > 0).toBe(true);
  expect(lines[n + 1]).toBe("## Standing request");
  expect(lines.slice(0, n).join("\n")).toContain("step 3 done");
  expect(r.messages.some(m => m.text.includes(LONG_REQUEST))).toBe(true);
});

test("transcript clipping keeps user instructions between large tool-result blocks", async ($, on) => {
  const noise = side => Array.from({ length: 300 }, (_, i) => ({
    role: "user", text: "", toolUses: [],
    toolResults: [{ text: side + " tool result " + i + ": " + "noise ".repeat(300) }],
  }));
  const first = "Keep the public API unchanged throughout this task.";
  const middle = "Also preserve the offline export and its documented keyboard shortcuts.";
  const last = "Continue with the requested implementation and verification.";
  const messages = [
    { role: "user", text: first, toolUses: [] },
    ...noise("before"),
    { role: "user", text: middle, toolUses: [] },
    ...noise("after"),
    { role: "user", text: last, toolUses: [] },
  ];
  const seen = world(on, answered("<summary>" + SUMMARY + "</summary><handoff>" + CARD + "</handoff>"));
  await $.session.compact({ trigger: "manual", messages });
  const transcript = seen.prompts[0].match(/^<transcript>\n([\s\S]*?)\n<\/transcript>/)[1];
  expect(transcript).toContain(first);
  expect(transcript).toContain(middle);
  expect(transcript).toContain(last);
  expect(transcript.indexOf(first) < transcript.indexOf(middle)).toBe(true);
  expect(transcript.indexOf(middle) < transcript.indexOf(last)).toBe(true);
  expect(transcript.length <= 420_000).toBe(true);
});

test("user text alone over the transcript limit stays bounded and keeps both ends", async ($, on) => {
  const messages = [
    { role: "user", text: "EARLIEST_REQUEST " + "a".repeat(230_000), toolUses: [] },
    { role: "assistant", text: "Recorded the first request.", toolUses: [] },
    { role: "user", text: "b".repeat(230_000) + " LATEST_REQUEST_END", toolUses: [] },
  ];
  const seen = world(on, answered("<summary>" + SUMMARY + "</summary><handoff>" + CARD + "</handoff>"));
  await $.session.compact({ trigger: "manual", messages });
  const transcript = seen.prompts[0].match(/^<transcript>\n([\s\S]*?)\n<\/transcript>/)[1];
  expect(transcript).toContain("EARLIEST_REQUEST");
  expect(transcript).toContain("LATEST_REQUEST_END");
  expect(transcript).toContain("omitted");
  expect(transcript.length <= 420_000).toBe(true);
});

test("large tool payloads in a user message cannot displace another user instruction", async ($, on) => {
  const payload = side => Array.from({ length: 300 }, (_, i) => ({
    text: side + " result " + i + ": " + "noise ".repeat(300),
  }));
  const middle = "Preserve the offline export and keyboard shortcuts before shipping.";
  const messages = [
    { role: "user", text: "Start by retaining the documented public interface.", toolUses: [], toolResults: payload("before") },
    { role: "user", text: middle, toolUses: [] },
    { role: "user", text: "Finish the implementation and verification without changing scope.", toolUses: [], toolResults: payload("after") },
  ];
  const seen = world(on, answered("<summary>" + SUMMARY + "</summary><handoff>" + CARD + "</handoff>"));
  await $.session.compact({ trigger: "manual", messages });
  const transcript = seen.prompts[0].match(/^<transcript>\n([\s\S]*?)\n<\/transcript>/)[1];
  expect(transcript).toContain(messages[0].text);
  expect(transcript).toContain(middle);
  expect(transcript).toContain(messages[2].text);
  expect(transcript.length <= 420_000).toBe(true);
});

test("a short mixed user message retains its complete original rendering", async ($, on) => {
  const messages = [{
    role: "user", text: "Keep the public interface as documented.",
    toolUses: [{ tool: "Read", input: { file_path: "a.ts" } }],
    toolResults: [{ text: "file content" }],
  }];
  const seen = world(on, answered("<summary>" + SUMMARY + "</summary><handoff>" + CARD + "</handoff>"));
  await $.session.compact({ trigger: "manual", messages });
  const transcript = seen.prompts[0].match(/^<transcript>\n([\s\S]*?)\n<\/transcript>/)[1];
  expect(transcript).toBe('USER: Keep the public interface as documented.\n[tool Read {"file_path":"a.ts"}]\n[result] file content');
});
