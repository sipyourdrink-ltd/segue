import { expect, test } from "claude-code/testing";
import type { Entry, Log } from "./userlog.ts";
import {
  LOG_CHARS, LOG_PREFIX, RECORD_CHARS, SUMMARY_PREFIX, body, carry, clean, emptyLog, endOf, fit, header, join, matchBack, parse, record,
  render, startOf, visible,
} from "./userlog.ts";

type Origin = { kind?: string; name?: string; asUser?: boolean };
const composer: Origin = { kind: "composer" };
const say = (log: Log, ...texts: string[]) => texts.reduce((l, t) => record(l, composer, false, t), log);
const texts = (own: readonly Entry[]) => own.map(e => e.text);
const user = (text: string) => ({ role: "user", text });
const agent = (text: string, toolUses: { tool: string; text?: string }[] = []) => ({ role: "assistant", text, toolUses });
const nothing: ReadonlySet<number> = new Set();

// A fixed sequence of pseudo-random numbers: a failing case can be run again.
function dice(seed: number): (n: number) => number {
  let a = seed;
  return n => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) % n;
  };
}

const ALPHABET = ["a", "Z", " ", "\n", "ж", "ש", "漢", "🙂", "👩‍🚀", "`", "[1]", "\n\n[2]\n", "…", "\"", ")"];
const randomText = (roll: (n: number) => number, max: number) => {
  const n = 1 + roll(max);
  let s = "";
  while (s.length < n) s += ALPHABET[roll(ALPHABET.length)];
  return s.trim() || "x";
};
const HALF = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?:^|[^\uD800-\uDBFF])[\uDC00-\uDFFF]/;

test("only the person's prompts are recorded; what the host cannot attest is kept with a note", () => {
  let log = emptyLog();
  for (const kind of ["composer", "bridge", "sdk"]) log = record(log, { kind }, false, `from ${kind}`);
  for (const kind of ["peer", "peer-send-message", "scheduled-trigger", "channel", "coordinator", "observer", "auto-continuation"]) {
    log = record(log, { kind }, false, `from ${kind}`);
  }
  log = record(log, { kind: "plugin", name: "x" } as Origin, false, "from a plugin");
  log = record(log, composer, true, "a meta prompt");
  log = record(log, undefined, false, "a host that does not say");
  expect(texts(log.own)).toEqual(["from composer", "from bridge", "from sdk"]);
  expect(log.count).toBe(3);

  log = record(log, { kind: "unclassified" }, false, "through a socket");
  log = record(log, { kind: "plugin", name: "x", asUser: true } as Origin, false, "as the user");
  log = record(log, { kind: "a-kind-of-next-year" }, false, "new kind");
  expect(texts(log.own).slice(3)).toEqual(["through a socket", "as the user", "new kind"]);
  expect(log.own.slice(3).every(e => e.unverified)).toBe(true);
  expect(header(log.own[3]!, 4)).toBe("[4] (the host does not say who sent it)");
  expect(header(log.own[0]!, 1)).toBe("[1]");
});

test("a task notification is kept apart, from its tag on", () => {
  const log = record(emptyLog(), { kind: "task-notification" }, true, "Note.\n<task-notification>\n<task-id>bg1</task-id>\n</task-notification>");
  expect(log.own).toEqual([]);
  expect(log.notices).toEqual(["<task-notification>\n<task-id>bg1</task-id>\n</task-notification>"]);
});

test("the host's wrappers are not the person's words, the text around them is", () => {
  const raw = "<system-reminder>\nLinked sessions now\n</system-reminder>\nKeep the old names.\n<ide_selection>x = 1</ide_selection>";
  expect(texts(record(emptyLog(), composer, false, raw).own)).toEqual(["Keep the old names."]);
  expect(record(emptyLog(), composer, false, "<system-reminder>only this</system-reminder>").own).toEqual([]);
});

test("without a record, what the transcript shows in the user's role is told apart by how it begins", () => {
  for (const text of [
    `${SUMMARY_PREFIX} The summary below…`, "[Request interrupted by user for tool use]", "[Image: source: /tmp/a.png]",
    "Base directory for this skill: /x\n\n# Skill", "Another Claude session sent a message: do it", "The cron plugin sent a message: do it",
  ]) expect(clean(text)).toBe("");
  // The same words from the person are theirs: with a record nothing is judged by its text.
  const pasted = `${SUMMARY_PREFIX} I paste it here to go on.`;
  expect(texts(say(emptyLog(), pasted).own)).toEqual([pasted]);
  expect(clean("The billing plugin sent a message to the wrong queue, fix it")).not.toBe("");
});

test("the request as version 0.12 re-issued it is unwrapped", () => {
  const again = "The user's standing request, verbatim as sent before the compaction. The summary above says how far it got.\n\n";
  expect(clean(again + again + "Refactor the parser.")).toBe("Refactor the parser.");
});

test("a repeated reply finds its own entry, counted from the end", () => {
  const own = ["brief", "yes", "also the docs", "yes", "yes"].map(text => ({ text }));
  expect([...matchBack(own, ["also  the docs", "yes", "yes"])].sort()).toEqual([[0, 2], [1, 3], [2, 4]]);
  expect(matchBack(own, ["never said"]).size).toBe(0);
});

test("the record decides who is the person; the transcript adds the dialog's answers and what a short reply answered", () => {
  const log = say(emptyLog(), "Refactor the parser and add tests.", "typed while a turn ran", "yes");
  const shown = visible([
    user("Refactor the parser and add tests."),
    user("# A skill's text, which nobody typed"),
    agent("Two ways to do it.", [{ tool: "AskUserQuestion", text: "Your questions have been answered: \"Which way?\"=\"The second\". You can now continue with these answers in mind." }]),
    agent("The second one renames a public symbol. Shall I go on?"),
    user("yes"),
  ]);
  const { own, person, unseen } = join(log, shown);
  expect(own).toEqual([
    { text: "Refactor the parser and add tests." },
    { text: "\"Which way?\"=\"The second\"", to: "a question dialog" },
    { text: "typed while a turn ran" },
    { text: "yes", to: "The second one renames a public symbol. Shall I go on?" },
  ]);
  expect([...person]).toEqual([0, 4]);
  expect(texts(unseen)).toEqual(["typed while a turn ran"]);
});

test("what was said before segue was loaded comes from the transcript, once", () => {
  const messages = [user("The brief."), agent("ok"), user("Never touch prod."), agent("ok"), user("Go on with part two now, please.")];
  const log = say(emptyLog(), "typed while a turn ran", "Go on with part two now, please.");
  const first = join(log, visible(messages));
  expect(texts(first.own)).toEqual(["The brief.", "Never touch prod.", "typed while a turn ran", "Go on with part two now, please."]);
  // After a compaction the record is whole: an unknown text in the user's role is the host's.
  const next = carry(log, log, first.own, "/c.md", []);
  expect(texts(join(next, visible([user("An unknown notice."), ...messages.slice(4)])).own)).toEqual(texts(first.own));
});

test("a prompt that arrives while the compaction runs is kept behind the log", () => {
  const before = say(emptyLog(), "one", "two");
  const now = say(before, "three");
  const after = carry(now, before, join(before, []).own, "/c.md", [{ text: "t", status: "pending" }]);
  expect(texts(after.own)).toEqual(["one", "two", "three"]);
  expect(after.count).toBe(3);
  expect(after.card).toBe("/c.md");
  expect(carry(now, before, before.own, "", []).card).toBe("");
});

test("a message cut in the record is whole again when the transcript still has it", () => {
  const long = `BEGIN ${"filler ".repeat(6000)}END`;
  const log = say(emptyLog(), long);
  expect(log.own[0]!.size).toBe(long.length);
  expect(body(log.own[0]!).length < RECORD_CHARS).toBe(true);
  expect(join(log, visible([user(long)])).own).toEqual([{ text: long }]);
  expect(join(log, visible([user(long.replace("END", "FIN"))])).own.length).toBe(2);
});

test("the longest messages are cut first, a short rule never", () => {
  const rules = Array.from({ length: 30 }, (_, i) => `Rule ${i}: keep file ${i} as it is.`);
  const page = (c: string) => `${c}-START ${c.repeat(20_000)} ${c}-END`;
  const own = [page("a"), ...rules, page("b")].map(text => ({ text }));
  const kept = fit(own, LOG_CHARS, "/cards/1.md");
  expect(kept.length).toBe(own.length);
  expect(texts(kept).slice(1, -1)).toEqual(rules);
  for (const [e, c] of [[kept[0]!, "a"], [kept.at(-1)!, "b"]] as [Entry, string][]) {
    expect(body(e).startsWith(`${c}-START`) && body(e).endsWith(`${c}-END`)).toBe(true);
    expect(header(e, 1)).toBe(`[1] (${page(c).length} chars, the middle is cut, whole in /cards/1.md)`);
  }
});

test("when even short messages are too many, the oldest go, but not the first", () => {
  const own = Array.from({ length: 900 }, (_, i) => ({ text: `Message number ${i} is a line of about sixty characters, ok.` }));
  const text = render(own, nothing, "/cards/1.md");
  expect(text).toContain("[1]\nMessage number 0 ");
  expect(text).toContain("[900]\nMessage number 899 ");
  const gone = Number(text.match(/Messages 2 to (\d+) no longer fit here and are in \/cards\/1\.md\./)?.[1]);
  expect(text).not.toContain(`[${gone}]\n`);
  expect(text).toContain(`[${gone + 1}]\nMessage number ${gone} `);
});

test("a message that stays in the conversation is named, not repeated", () => {
  const text = render([{ text: "The brief." }, { text: "The last prompt." }], new Set([1]), "");
  expect(text).toContain("[1]\nThe brief.");
  expect(text).toContain("[2] follows below, verbatim");
  expect(text).not.toContain("The last prompt.");
});

test("a cut leaves both ends and never half a character", () => {
  expect(startOf("ab🙂cd", 3)).toBe("ab");
  expect(startOf("ab🙂cd", 4)).toBe("ab🙂");
  expect(endOf("ab🙂cd", 3)).toBe("cd");
  expect(endOf("ab🙂cd", 4)).toBe("🙂cd");
  expect(startOf("🙂", 0) + endOf("🙂", 0) + startOf("🙂", 1) + endOf("🙂", 1)).toBe("");
});

test("property: any log fits its budget, in order, in valid characters, with nothing cut that is shorter than a cut message", () => {
  for (let seed = 1; seed <= 150; seed++) {
    const roll = dice(seed);
    const own = Array.from({ length: 1 + roll(120) }, () => ({ text: randomText(roll, roll(8) ? 200 : 9000) }));
    const budget = 2000 + roll(20_000);
    const kept = fit(own, budget, roll(2) ? "/home/u/.claude/handoffs/2026-10-04-161207-01234567.md" : "");
    const size = kept.reduce((n, e, i) => n + header(e, i + 1).length + body(e).length + 3, 0);
    if (size > budget) throw new Error(`seed ${seed}: ${size} over ${budget}`);
    if (HALF.test(kept.map(body).join("\n"))) throw new Error(`seed ${seed}: half a character`);
    // The first and the newest stay, and what is kept stays in its order.
    const gone = own.length - kept.length;
    kept.forEach((e, k) => {
      const whole = own[k ? k + gone : 0]!.text;
      const isWhole = e.tail === undefined;
      if (isWhole ? e.text !== whole : !(whole.startsWith(e.text) && whole.endsWith(e.tail || "") && e.size === whole.length)) throw new Error(`seed ${seed}: entry ${k}`);
    });
    const line = Math.max(0, ...kept.filter(e => e.tail !== undefined).map(e => body(e).length));
    if (kept.some(e => e.tail !== undefined && (e.size || 0) <= line)) throw new Error(`seed ${seed}: a short one is cut`);
  }
});

test("property: a log cut again and again keeps both ends, the true length and one marker", () => {
  for (let seed = 1; seed <= 60; seed++) {
    const roll = dice(seed);
    const whole = randomText(roll, 12_000);
    let own: Entry[] = [{ text: whole }, { text: "a rule" }];
    for (let budget = 9000; budget > 400; budget -= 200 + roll(900)) own = fit(own, budget, `/cards/${budget}.md`);
    const [e, rule] = own as [Entry, Entry];
    expect(rule).toEqual({ text: "a rule" });
    if (e.tail === undefined) continue;
    expect(e.size).toBe(whole.length);
    expect(whole.startsWith(e.text) && whole.endsWith(e.tail || "")).toBe(true);
    expect(body(e).split(" chars cut] …").length - whole.split(" chars cut] …").length).toBe(1);
  }
});

test("property: a rule said once outlives any number of compactions", () => {
  for (let seed = 1; seed <= 20; seed++) {
    const roll = dice(seed);
    let log = say(emptyLog(), "Rework the importer in eight parts.", `Leave src/frozen-${seed}.ts alone.`);
    for (let round = 0; round < 15; round++) {
      const said = Array.from({ length: roll(4) }, () => randomText(roll, 3000));
      log = say(log, ...said);
      const { own } = join(log, visible([user(`${SUMMARY_PREFIX} …`), ...said.filter(() => roll(2)).map(user)]));
      const text = render(own, nothing, "/cards/1.md");
      if (!text.includes(`Leave src/frozen-${seed}.ts alone.`)) throw new Error(`seed ${seed}, round ${round}: the rule is gone`);
      if (!text.includes("Rework the importer in eight parts.")) throw new Error(`seed ${seed}, round ${round}: the task is gone`);
      if (text.length > LOG_CHARS + 1200) throw new Error(`seed ${seed}, round ${round}: ${text.length} chars`);
      log = carry(log, log, own, "/cards/1.md", []);
    }
  }
});

test("the log is read back from the conversation where the engine keeps no record", () => {
  const own: Entry[] = [
    { text: "The brief,\n\nin two paragraphs." },
    { text: "yes", to: "Shall I \"rename\" it (all of it)?" },
    { text: "BEGIN", tail: "END", size: 4000, card: "/home/u/my cards/2026-10-04-161207-01234567.md" },
    { text: "via a socket", unverified: true },
    { text: "The last prompt." },
  ];
  const text = render(own, new Set([4]), "/c.md");
  expect(text.startsWith(LOG_PREFIX)).toBe(true);
  expect(parse(text)).toEqual(own.slice(0, 4));

  // Two compactions without a record: the second log has what the first carried and what was said since.
  const second = join(emptyLog(), visible([user(`${SUMMARY_PREFIX} …`), user(text), user("The last prompt."), agent("Done."), user("Now the release notes for all of it, please.")]));
  expect(second.own).toEqual([...own, { text: "Now the release notes for all of it, please." }]);
  expect([...second.person]).toEqual([2, 4]);
});

test("property: reading the log back loses no text", () => {
  for (let seed = 1; seed <= 80; seed++) {
    const roll = dice(seed);
    const own = Array.from({ length: 1 + roll(12) }, () => ({ text: randomText(roll, 400) }));
    const read = parse(render(own, nothing, ""));
    // A text with a line that looks like the next header may come back in two pieces, never shorter.
    const flat = (list: readonly Entry[]) => list.map(body).join("").replace(/\s|\[\d+\]/g, "");
    if (flat(read) !== flat(own)) throw new Error(`seed ${seed}`);
  }
});
