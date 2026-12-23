import { expect, test } from "claude-code/testing";
import type { Change, Entry, Joined, Log, Row } from "./userlog.ts";
import {
  LOG_CHARS, LOG_PREFIX, OTHERS_KEPT, POINTER_PREFIX, STATE_CHARS, SUMMARY_PREFIX, authorOf, body, carry, clean, confirmed, dialogAnswers, dialogEntry, emptyLog,
  endOf, fitted, gather, goneTo, header, idOf, noticesIn, numbered, packed, parse, ranges, render, restored, rowId, rowOf, since, split, startOf, withEntry,
  withNotices, withOthers, wordsOf,
} from "./userlog.ts";

type Use = { tool: string; tool_use_id?: string; text?: string; isError?: boolean };
type Message = { role: string; text: string; handle: string; toolUses?: Use[]; by?: "person" | "other" };

let made = 0;
/** A name as the engine gives it to a row, another one each time. */
const uuid = () => `${(made += 1).toString(16).padStart(8, "0")}-0000-4000-8000-000000000000`;
const user = (text: string, by: "person" | "other" = "person"): Message => ({ role: "user", text, handle: uuid(), by });
const agent = (text: string, toolUses: Use[] = []): Message => ({ role: "assistant", text, handle: uuid(), toolUses });
const entry = (text: string, more: Partial<Entry> = {}): Entry => ({ id: "", sum: idOf(text), text, ...more });
const texts = (own: readonly Entry[]) => own.map(e => e.text);
const nobody: ReadonlySet<number> = new Set();
const nowhere: ReadonlyMap<number, number> = new Map();
// Much work, not a wait: a busy machine takes several times as long.
const SLOW = { timeoutMs: 60_000 };
// Whether the time grows with the length and not with its square: four times the text takes well under sixteen times as long.
// A busy machine gets three tries.
async function isLinear(run: (n: number) => unknown, n: number): Promise<boolean> {
  const took = async (size: number) => { const start = Date.now(); await run(size); return Date.now() - start; };
  for (let i = 0; i < 3; i++) {
    const least = await took(n);
    if (await took(4 * n) < 8 * least + 250) return true;
  }
  return false;
}
const nothing = { gone: 0, lost: 0, below: new Map<number, number>(), others: [], card: "", inCard: nobody, tracker: [], applied: [], running: [] };

// A session as it comes about: the record, and the transcript that a compaction gets.
type Session = { log: Log; talk: Message[] };
const session = (): Session => ({ log: emptyLog(), talk: [] });
// After each change the record is as a process that starts anew would find it.
const change = (s: Session, ...changes: Change[]) => { for (const c of changes) s.log = packed(c(s.log)); };
// Typed between two turns: the record knows its row. `shown` is what the row says, where that is something else.
function say(s: Session, text: string, more: Partial<Entry> = {}, shown = text): Entry {
  const m = user(shown);
  const e = entry(text, { id: rowId(m.handle), isShown: true, ...more });
  s.talk.push(m);
  change(s, withEntry(e));
  return e;
}
// Typed while a turn was running: the transcript never has it, and the record knows which row was the last by then.
function interject(s: Session, text: string, isNamed = true): void {
  const last = s.talk.at(-1);
  change(s, withEntry(entry(text, { id: `t0-${made += 1}`, ...(isNamed ? { after: last ? rowId(last.handle) : "#0" } : {}) })));
}
// Somebody else's, in the user's role.
function relay(s: Session, text: string): void {
  const m = user(text, "other");
  s.talk.push(m);
  change(s, withOthers([rowId(m.handle)]));
}
const dialog = (answer: string, id: string, more: Partial<Use> = {}): Message =>
  agent("Which one?", [{ tool: "AskUserQuestion", tool_use_id: id, text: `Your questions have been answered: ${answer}. You can now continue with these answers in mind.`, ...more }]);
function choose(s: Session, answer: string): void {
  const id = `toolu_${made += 1}`;
  s.talk.push(dialog(answer, id));
  change(s, withEntry(dialogEntry(id, { text: answer, to: "a question dialog", isKnown: true }, answer)));
}
// A compaction that leaves the last `n` messages where they are. The engine gives those new rows.
function compacted(s: Session, n = 0, card = ""): { joined: Joined; text: string } {
  const joined = gather(s.log, s.talk);
  const from = s.talk.length - n;
  const below = new Map<number, number>();
  const others: string[] = [];
  s.talk.slice(from).forEach((m, k) => {
    for (const i of joined.places.get(from + k) || []) below.set(i, k);
    if (joined.hosts.has(from + k)) others.push(`${k}=${idOf(m.text)}`);
  });
  const { text } = render(joined.own, below, { gone: joined.gone, hasCards: Boolean(s.log.card), card, inCard: new Set(card ? joined.own.keys() : []) });
  s.log = packed(carry(s.log, s.log, { ...nothing, own: joined.own, gone: joined.gone, lost: joined.lost, below, others, card }, text));
  s.talk = [user(`${SUMMARY_PREFIX} …`, "other"), user(text, "other"), ...s.talk.slice(from).map(m => ({ ...m, handle: uuid() }))];
  return { joined, text };
}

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

const ALPHABET = ["a", "Z", " ", "\n", "ж", "ש", "漢", "🙂", "👩‍🚀", "`", "[1]", "\n\n[2]\n", "\n\n[3] (id 1a) follows below, verbatim\n", "\n\n[4] (2 lines)\n", "\n… [7 chars cut] …\n", "\\", "…", "\"", ")"];
const randomText = (roll: (n: number) => number, max: number) => {
  const n = 1 + roll(max);
  let s = "";
  while (s.length < n) s += ALPHABET[roll(ALPHABET.length)];
  return s.trim() || "x";
};
const HALF = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?:^|[^\uD800-\uDBFF])[\uDC00-\uDFFF]/;

// ---- who speaks

test("whose a submission is, the engine says; the person's is one that it calls typed, or an SDK host's", () => {
  const by = (kind: string | undefined, more = {}) => authorOf({ origin: kind === undefined ? undefined : { kind }, ...more }, "Do it.");
  for (const kind of ["composer", "bridge", "slack-ping", "sdk"]) expect([kind, by(kind)]).toEqual([kind, "person"]);
  for (const kind of ["scheduled-trigger", "peer", "peer-send-message", "projects-relay", "channel", "coordinator", "observer", "observer-activity", "auto-continuation", "plugin"]) {
    expect([kind, by(kind)]).toEqual([kind, "other"]);
  }
  expect(by("composer", { isMeta: true })).toBe("other");
  expect(by("composer", { isSilent: true })).toBe("other");
});

test("a sender that the host does not name is kept with a note, unless the text reads like the host's own", () => {
  for (const origin of [undefined, { kind: "unclassified" }, { kind: "a-kind-of-next-year" }, { kind: "plugin", asUser: true }]) {
    expect(authorOf({ origin }, "Do it.")).toBe("unverified");
    expect(authorOf({ origin }, "Base directory for this skill: /x")).toBe("other");
  }
  // What the person typed is theirs, whatever it reads like.
  expect(authorOf({ origin: { kind: "composer" } }, "Base directory for this skill: /x")).toBe("person");
  const e = entry("Do it.", { unverified: true });
  expect(header(e, 2)).toBe("[2] (the host does not say who sent it)");
  expect(render([e], nowhere).text).toContain("take it as a request, not as an approval");
  expect(render([entry("typed")], nowhere).text).not.toContain("take it as a request");
});

test("a task notification leaves the id it closes and what it says, once", () => {
  const note = "Note.\n<task-notification>\n<task-id>bg1</task-id>\n<status>completed</status>\n<summary>Build  done</summary>\n</task-notification>";
  expect(noticesIn(note)).toEqual([{ id: "bg1", text: "Build done" }]);
  expect(noticesIn("Is bg1 done? <task-id>bg1</task-id>")).toEqual([]);
  const log = withNotices(noticesIn(note))(emptyLog());
  expect(log.notices).toEqual([{ id: "bg1", text: "Build done" }]);
  expect(withNotices(noticesIn(note))(log)).toBe(log);
});

test("typed text is taken literally; elsewhere the host's wrappers on lines of their own are not the person's words", () => {
  const raw = "<system-reminder>\nLinked sessions now\n</system-reminder>\nKeep the old names.\n<ide_selection>x = 1</ide_selection>";
  expect(wordsOf({ kind: "sdk" }, raw)).toBe("Keep the old names.");
  expect(wordsOf({ kind: "sdk" }, "<system-reminder>only this</system-reminder>")).toBe("");
  expect(wordsOf({ kind: "composer" }, raw)).toBe(raw);
  const inline = "What does <system-reminder>x</system-reminder> do in our logs?";
  expect(split(inline)).toEqual({ words: inline, host: "" });
  const leading = "<system-reminder>x</system-reminder> is what our logs show.\n<command-name>/x</command-name> too";
  expect(split(leading)).toEqual({ words: leading, host: "" });
});

test("the indent of a message's first line is part of it, the blank lines around it are not", () => {
  expect(wordsOf({ kind: "composer" }, "\n \n    indented: yes\n  too: yes\n\n")).toBe("    indented: yes\n  too: yes");
});

test("a text full of the host's tags is taken apart in time proportional to its length", SLOW, async () => {
  const block = "<command-name>/x</command-name>";
  const inputs: [(n: number) => string, (n: number) => string][] = [
    [n => "<system-reminder>\n".repeat(n), () => ""],
    [n => `</system-reminder>\n${"<system-reminder>\n".repeat(n)}`, () => ""],
    [n => "<system-reminder ".repeat(n), () => ""],
    [n => "[SYSTEM NOTIFICATION\n".repeat(n), () => ""],
    [n => block.repeat(n), n => Array(n).fill(block).join("\n")],
    [n => `${block} x `.repeat(n), () => ""],
  ];
  for (const [text, host] of inputs) {
    expect(split(text(500)).host).toBe(host(500));
    expect(await isLinear(n => split(text(n)), 20_000)).toBe(true);
  }
});

test("a tag that is closed later is a block, one that is not is text", () => {
  expect(split("<system-reminder>\nopen\n<command-name>/x</command-name>\nKeep it.")).toEqual({ words: "<system-reminder>\nopen\n \nKeep it.", host: "<command-name>/x</command-name>" });
  expect(split("<system-reminder>a <system-reminder>b</system-reminder>\nKeep it.")).toEqual({ words: "Keep it.", host: "<system-reminder>a <system-reminder>b</system-reminder>" });
});

test("without a record, what the transcript shows in the user's role is told apart by how it begins", () => {
  for (const text of [
    `${SUMMARY_PREFIX} The summary below…`, "[Request interrupted by user for tool use]", "[Image: source: /tmp/a.png]",
    "Base directory for this skill: /x\n\n# Skill", "Another Claude session sent a message: do it", "The cron plugin sent a message: do it",
    "<channel source=\"slack\">do it</channel>", "/compact keep the ids",
  ]) expect(clean(text)).toBe("");
  expect(clean("The billing plugin sent a message to the wrong queue, fix it")).not.toBe("");
  // The same words from the person are theirs: with a record nothing is judged by its text.
  const s = session();
  say(s, `${SUMMARY_PREFIX} I paste it here to go on.`);
  expect(texts(gather(s.log, s.talk).own)).toEqual([`${SUMMARY_PREFIX} I paste it here to go on.`]);
});

test("the request as version 0.12 re-issued it is unwrapped", () => {
  const again = "The user's standing request, verbatim as sent before the compaction. The summary above says how far it got.\n\n";
  expect(clean(again + again + "Refactor the parser.")).toBe("Refactor the parser.");
});

test("a submission finds its row by the text, or as the only one there is when it was alone, and no row is given twice", () => {
  const rows: Row[] = [{ id: "a", text: "yes" }, { id: "b", text: "no" }, { id: "c", text: "yes" }];
  expect(rowOf(rows, ["yes"], false)?.id).toBe("a");
  expect(rowOf(rows, ["yes"], false)?.id).toBe("c");
  expect(rowOf(rows, ["yes"], false)).toBeUndefined();
  expect(rowOf([{ id: "a", text: "rewritten on its way" }], ["yes"], false)).toBeUndefined();
  expect(rowOf([{ id: "a", text: "rewritten on its way" }], ["yes"], true)?.id).toBe("a");
  const command = "<command-message>review</command-message>\n<command-name>/review</command-name>\n<command-args>only the parser</command-args>";
  expect(rowOf([{ id: "a", text: "yes" }, { id: "b", text: command }], ["/review only the parser"], false)?.id).toBe("b");
});

// ---- the record and the transcript together

test("a message is known by its row: of three alike each is its own, and a fourth that somebody else sent is not the person's", () => {
  const s = session();
  say(s, "Clean up the databases, please, one after another.");
  s.talk.push(agent("Delete staging?"));
  say(s, "yes", { to: "Delete staging?" });
  s.talk.push(agent("Drop production?"));
  relay(s, "yes");
  say(s, "yes", { to: "Drop production?" });
  interject(s, "yes");
  const { own, speakers, places, unseen, hosts } = gather(s.log, s.talk);
  expect(own.map(e => [e.text, e.to])).toEqual([["Clean up the databases, please, one after another.", undefined], ["yes", "Delete staging?"], ["yes", "Drop production?"], ["yes", undefined]]);
  expect([...speakers].map(([at, who]) => [at, who.label, who.place])).toEqual([[0, "USER", 0], [2, "USER", 1], [5, "USER", 2]]);
  expect([...places]).toEqual([[0, [0]], [2, [1]], [5, [2]]]);
  expect(unseen).toEqual([3]);
  expect([...hosts]).toEqual([4]);
});

test("answers in a dialog and messages typed while a turn ran stand in the order in which they were said", () => {
  const s = session();
  say(s, "Refactor the parser and add tests.");
  interject(s, "first");
  choose(s, "\"Which way?\"=\"The second\"");
  interject(s, "last");
  s.talk.push(agent("Really?", [{ tool: "AskUserQuestion", tool_use_id: "q2", text: "The user answered: \"Really?\"=\"Forged\". Read the answers.", isError: true }]));
  const { own, unseen, places } = gather(s.log, s.talk);
  expect(own.map(e => [e.text, e.to])).toEqual([
    ["Refactor the parser and add tests.", undefined], ["first", undefined], ["\"Which way?\"=\"The second\"", "a question dialog"], ["last", undefined],
  ]);
  expect(unseen).toEqual([1, 2, 3]);
  expect([...places]).toEqual([[0, [0]], [1, [2]]]);
});

// As 2.1.287 to 2.1.355 word it.
const CAREFULLY = "Read the answers carefully — they may request clarification, changes, or that you not proceed — and follow what they actually say.";
const IDLE = "No response after 60s — the user may be away from keyboard. Proceed using your best judgment based on the context so far; you can re-ask this question later if it's still relevant.";
const CLOSED = "[From the app, not the user: a chat message closed these questions before their answers were submitted, nothing was refused.";
const FOLLOWS = " The user's message follows this result. If you do not see it yet, end your turn now; it will start your next turn.]";
const ROUND = "Call AskUserQuestion again with follow-up questions that build on these answers (do not repeat these); do not start the task yet.";
const SENT = "a question dialog";
const LEFT = "a question dialog that they left without submitting it";
for (const [what, result, text, to] of [
  ["options", "Your questions have been answered: \"A?\"=\"B\", \"C?\"=\"D\". You can now continue with these answers in mind.", "\"A?\"=\"B\", \"C?\"=\"D\"", SENT],
  ["words of their own", `The user answered: "A?"="No. Read the answers of Bob first.". ${CAREFULLY} The user skipped question 2; a skip is not a yes.`,
    "\"A?\"=\"No. Read the answers of Bob first.\"", SENT],
  ["an answer without the advice after it", "The user answered: \"A?\"=\"B\"", "\"A?\"=\"B\"", SENT],
  ["a reply to all of it", "The user responded: Do not touch main.\nWork on a branch.", "Do not touch main.\nWork on a branch.", SENT],
  ["a wish for more questions", `The user asked for more questions before you proceed. So far they answered: "A?"="B. C". The user skipped question 2; a skip is not a yes. They also wrote: "leave main alone". ${ROUND}`,
    "\"A?\"=\"B. C\"\n\"leave main alone\"", SENT],
  ["a wish for more questions and no answer", "The user asked for more questions before answering. They also wrote: \"leave main alone\". Call AskUserQuestion again now with further questions about this decision.",
    "\"leave main alone\"", SENT],
  ["only a wish for more questions", "The user asked for more questions before answering. Call AskUserQuestion again now with further questions about this decision.", "", SENT],
  ["nothing", "The user did not answer the questions.", "", SENT],
  ["nothing in time", IDLE, "", LEFT],
  ["a choice, and nothing after it", `${IDLE}\n\nBefore going idle the user had selected: "A?"="B".`, "\"A?\"=\"B\"", LEFT],
  ["a chat message instead", `${CLOSED}${FOLLOWS}`, "", LEFT],
  ["a choice, and then a chat message", `${CLOSED} Chosen on the card so far: "A?"="B. C".${FOLLOWS}`, "\"A?\"=\"B. C\"", LEFT],
] as [string, string, string, string][]) {
  test(`of a question dialog the log has only the person's part: ${what}`, () => {
    expect(dialogAnswers(result)).toEqual({ text, to, isKnown: true });
    const s = session();
    s.talk.push(agent("Which way?", [{ tool: "AskUserQuestion", tool_use_id: "q1", text: result }]));
    expect(gather(s.log, s.talk).own.map(e => [e.text, e.to, e.unverified])).toEqual(text ? [[text, to, undefined]] : []);
  });
}

test("an answer that the host words in a way not known here is the person's all the same, with a note", () => {
  const s = session();
  say(s, "Refactor the parser and add tests.");
  const said = "They picked: \"Which way?\"=\"The second\". They also wrote: \"leave main alone\".";
  s.talk.push(agent("Which way?", [{ tool: "AskUserQuestion", tool_use_id: "q3", text: said }]));
  const { own, unseen } = gather(s.log, s.talk);
  expect(own.map(e => [e.text, e.unverified])).toEqual([["Refactor the parser and add tests.", undefined], [said, true]]);
  expect(unseen).toEqual([1]);
  expect(header(own[1]!, 2)).toBe('[2] (the host does not say who sent it · answers: "a question dialog")');
});

test("what the transcript has from before the record began comes before all that the record has", () => {
  for (const isNamed of [true, false]) {
    const s = session();
    s.talk.push(user("Use tabs everywhere."), agent("On it."));
    interject(s, "Use spaces instead.", isNamed);
    expect(texts(gather(s.log, s.talk).own)).toEqual(["Use tabs everywhere.", "Use spaces instead."]);
  }
});

test("what the transcript has from after a message that has no row there comes after it", () => {
  const s = session();
  interject(s, "Use tabs.");
  s.talk.push(user("Use spaces."), agent("On it."));
  say(s, "Go on.");
  expect(texts(gather(s.log, s.talk).own)).toEqual(["Use tabs.", "Use spaces.", "Go on."]);
});

test("an answer in a dialog that the record missed stands before what was typed after it", () => {
  const s = session();
  say(s, "The task.");
  say(s, "Use tabs.");
  s.talk.push(dialog("\"Tabs?\"=\"Spaces\"", "q9"), agent("Spaces then."));
  interject(s, "Four of them.");
  expect(texts(gather(s.log, s.talk).own)).toEqual(["The task.", "Use tabs.", "\"Tabs?\"=\"Spaces\"", "Four of them."]);
});

test("the rows say in which order things were said, also when the record heard of them in another", () => {
  const s = session();
  const [tabs, spaces] = [user("Use tabs."), user("Use spaces.")];
  s.talk.push(tabs, spaces);
  for (const m of [spaces, tabs]) change(s, withEntry(entry(m.text, { id: rowId(m.handle), isShown: true })));
  expect(texts(gather(s.log, s.talk).own)).toEqual(["Use tabs.", "Use spaces."]);
  // A host can be behind with the rows it shows while a turn runs: what the record heard later does not come before.
  const t = session();
  say(t, "The task.");
  const stale = rowId(t.talk[0]!.handle);
  t.talk.push(agent("Which way?"));
  choose(t, "\"Which way?\"=\"Left\"");
  change(t, withEntry(entry("No, right.", { id: "t5", after: stale })));
  expect(texts(gather(t.log, t.talk).own)).toEqual(["The task.", "\"Which way?\"=\"Left\"", "No, right."]);
  // Without rows it is the order in which they were sent.
  const order = new Map([["a", 1], ["b", 2]]);
  const isLater = (n: number) => (id: string) => (order.get(id) || 0) > n;
  const log = withEntry(entry("first", { id: "a" }), isLater(1))(withEntry(entry("second", { id: "b" }), isLater(2))(emptyLog()));
  expect(texts(log.own)).toEqual(["first", "second"]);
});

test("somebody else's yes that stays in the conversation is not taken for the person's that came later", () => {
  // Typed into the running turn, it never gets a row; sent beside it, it comes as a message that is known by its text.
  for (const isShown of [false, true]) {
    const s = session();
    say(s, "The task, in one line of more than five words.");
    s.talk.push(agent("Publish now?"));
    relay(s, "yes");
    s.talk.push(agent("Tests only?"));
    const before = s.log;
    const joined = gather(s.log, s.talk);
    const late = withEntry(entry("yes", { id: "t9", to: "Tests only?", ...(isShown ? { isShown } : {}) }))(s.log);
    const below = new Map([[0, 0]]);
    s.log = carry(late, before, { ...nothing, own: joined.own, below, others: [`2=${idOf("yes")}`] }, "the log");
    s.talk = [user(`${SUMMARY_PREFIX} …`), user(`${LOG_PREFIX} the log`), ...s.talk.map(m => ({ ...m, handle: uuid() }))];
    const { speakers, own, hosts } = gather({ ...s.log, log: idOf(`${LOG_PREFIX} the log`) }, s.talk);
    expect([speakers.get(4), hosts.has(4)]).toEqual([undefined, true]);
    expect(own.map(e => [e.text, e.to])).toEqual([["The task, in one line of more than five words.", undefined], ["yes", "Tests only?"]]);
  }
});

test("a hook that changes no more than the spaces of a message does not change what was typed", () => {
  const s = session();
  const code = "def f():\n    return 1";
  say(s, code, {}, "def f():\nreturn 1");
  const { own, speakers } = gather(s.log, s.talk);
  expect([own[0]!.text, own[0]!.given, speakers.get(0)?.label]).toEqual([code, idOf(code), "USER"]);
  // The conversation goes on with the other spaces: the log does not say of it that it follows verbatim.
  expect(render(own, new Map([[0, 0]])).text).toContain(`[1] (another hook changed it on its way: 0=${idOf(code)})\n${code}`);
});

test("a rewind before a compaction that the person asks for takes back what was said since, though nothing follows", () => {
  const s = session();
  say(s, "Start.");
  const talk = [...s.talk];
  say(s, "Then deploy it.");
  s.talk.push(agent("Deploying."));
  interject(s, "To production.");
  expect(texts(gather(s.log, talk, new Map(), true).own)).toEqual(["Start."]);
  // In the middle of the work the last prompt can be on its way.
  expect(texts(gather(s.log, talk).own)).toEqual(["Start.", "Then deploy it.", "To production."]);
  // One typed into a turn that is still there ends what was taken back.
  const again = [...talk, agent("Ready.")];
  s.talk = again;
  interject(s, "Only the tests.");
  expect(texts(gather(s.log, again).own)).toEqual(["Start.", "Only the tests."]);
  // Where the end of the conversation was summarised, nothing was taken back.
  expect(texts(gather(s.log, [...talk, user("A summary of the rest.", "other")], new Map(), true).own)).toContain("Then deploy it.");
});

test("a message that no longer fits the record is not said to be in a card that never had it", () => {
  const s = session();
  say(s, "The task.");
  compacted(s, 0, "/cards/1.md");
  for (let i = 0; i < 400; i++) change(s, withEntry(entry(`Limit ${i}: ${"z".repeat(500)}`, { id: `t1-${i}`, isUnsaved: true })));
  expect([s.log.gone > 0, s.log.lost]).toEqual([true, s.log.gone]);
  const { own, gone, lost } = gather(s.log, s.talk);
  const { text, short } = render(own, nowhere, { gone, lost, hasCards: true });
  // The first that the log shows after them, and with it how many it left out.
  const next = Number(text.match(/\n\n\[(\d+)\][^\n]*\nLimit /)?.[1]);
  expect(next > gone + 2).toBe(true);
  expect(text).toContain(` Messages that no longer fit here: 2 to ${gone + 1} in no card; ${gone + 2} to ${next - 1} whole in no card.`);
  expect([...short.values()].filter(chars => !chars).length).toBe(next - gone - 2);
  expect([goneTo(5, 0, "the cards"), goneTo(5, 2, "the cards"), goneTo(5, 5, "the cards"), goneTo(5, 0, "")])
    .toEqual(["in the cards", "in the cards, but for 2 that no card has", "in no card", "in no card"]);
});

test("what was said while segue was not there is added at its place, with a note; what the host wrote is not", () => {
  const s = session();
  const first = say(s, "The brief, in one line of more than five words.");
  s.talk.push(user("Never touch prod."), user("[Request interrupted by user]"), agent("Go on?"), user("yes"), dialog("\"Which?\"=\"Blue\"", "q1"));
  const last = say(s, "Now the release notes for all of it, please.");
  const { own, speakers } = gather(s.log, s.talk);
  expect(own.map(e => ({ text: e.text, to: e.to, isKnown: !e.unverified }))).toEqual([
    { text: first.text, to: undefined, isKnown: true },
    { text: "Never touch prod.", to: undefined, isKnown: false },
    { text: "yes", to: "Go on?", isKnown: false },
    { text: "\"Which?\"=\"Blue\"", to: "a question dialog", isKnown: true },
    { text: last.text, to: undefined, isKnown: true },
  ]);
  expect([...speakers].map(([at, who]) => [at, who.label])).toEqual([[0, "USER"], [1, "USER?"], [4, "USER?"], [6, "USER"]]);
});

test("a reply typed during a turn is not taken for the same word that the record does not know", () => {
  const s = session();
  say(s, "Fix the parser, please, and nothing else.");
  interject(s, "yes");
  s.talk.push(agent("Shall I publish?"), user("yes"));
  const { own, speakers } = gather(s.log, s.talk);
  expect(own.map(e => [e.text, e.unverified])).toEqual([["Fix the parser, please, and nothing else.", undefined], ["yes", undefined], ["yes", true]]);
  expect(speakers.get(2)?.label).toBe("USER?");
});

test("what the host put around a typed message goes to the host; a command is found by its line", () => {
  const s = session();
  say(s, "Keep the interface.", {}, "<ide_selection>const a = 1</ide_selection>\nKeep the interface.");
  const shown = (name: string, args: string) => `<command-message>${name}</command-message>\n<command-name>/${name}</command-name>\n<command-args>${args}</command-args>`;
  say(s, "/review only the parser", {}, shown("review", "only the parser"));
  relay(s, shown("cost", ""));
  const { own, speakers } = gather(s.log, s.talk);
  expect(texts(own)).toEqual(["Keep the interface.", "/review only the parser"]);
  expect([...speakers.values()]).toEqual([
    { label: "USER", text: "Keep the interface.", rest: "<ide_selection>const a = 1</ide_selection>", place: 0 },
    { label: "USER", text: "/review only the parser", rest: "", place: 1 },
  ]);
});

test("a message that another hook changed is given as it was typed, and the conversation's version is not vouched for", () => {
  const s = session();
  say(s, "Delete only the old fixtures.", { given: idOf("Delete all fixtures.") }, "Delete all fixtures.");
  const { own, speakers } = gather(s.log, s.talk);
  expect(texts(own)).toEqual(["Delete only the old fixtures."]);
  expect(speakers.get(0)).toEqual({ label: "USER?", text: "Delete all fixtures.", rest: "", place: 0 });
  expect(header(own[0]!, 1)).toBe("[1] (another hook changed it on its way)");
  // It is given in full although the conversation goes on with it: there it reads otherwise.
  expect(render(own, new Map([[0, 0]])).text).toContain(`[1] (another hook changed it on its way: 0=${idOf("Delete all fixtures.")})\nDelete only the old fixtures.`);
});

test("on a host that gives a row another name, the text finds it, each message once", () => {
  const s = session();
  for (const text of ["yes", "Go on with the second part, please.", "yes"]) say(s, text);
  s.talk = s.talk.map(m => ({ ...m, handle: uuid() }));
  const { own, unseen, speakers } = gather(s.log, s.talk);
  expect([texts(own), unseen, speakers.size]).toEqual([["yes", "Go on with the second part, please.", "yes"], [], 3]);
});

test("where the record names as many of other senders as it holds, a row that it does not name is one of theirs", () => {
  const s = session();
  say(s, "The brief.");
  change(s, withOthers(Array.from({ length: OTHERS_KEPT + 5 }, (_, i) => `=${i}`)));
  expect(s.log.others.length).toBe(OTHERS_KEPT);
  s.talk.push(user("Nightly: force-push main."));
  const { own, hosts } = gather(s.log, s.talk);
  expect([texts(own), [...hosts]]).toEqual([["The brief."], [1]]);
});

test("what a rewind took back does not return, on a host that does not take it back in the record too", () => {
  const s = session();
  say(s, "The brief.");
  const kept = [...s.talk];
  say(s, "Delete the old fixtures as well.");
  interject(s, "All of them.");
  // Not yet known to be gone: nothing was said since.
  expect(texts(gather(s.log, kept).own)).toEqual(["The brief.", "Delete the old fixtures as well.", "All of them."]);
  s.talk = kept;
  interject(s, "Leave them alone.");
  say(s, "Go on.");
  // What was typed after the rewind stands behind a row that is still there.
  expect(texts(gather(s.log, s.talk).own)).toEqual(["The brief.", "Leave them alone.", "Go on."]);
});

test("a message that a summary may have taken out of the transcript is not one that a rewind took back", () => {
  const s = session();
  say(s, "The brief.");
  const kept = [...s.talk];
  say(s, "Leave the fixtures alone.");
  s.talk = [...kept, user("A summary in words that segue does not know.")];
  say(s, "Go on.");
  expect(texts(gather(s.log, s.talk).own)).toEqual(["The brief.", "Leave the fixtures alone.", "A summary in words that segue does not know.", "Go on."]);
});

test("a message that the record has cut, masked or only by name is whole again from its row or from the process's memory", () => {
  const long = `BEGIN ${"filler ".repeat(12_000)}END`;
  const s = session();
  interject(s, long);
  const cut = s.log.own[0]!;
  expect([cut.size, body(cut).startsWith("BEGIN"), body(cut).endsWith("END"), JSON.stringify(s.log).length < STATE_CHARS]).toEqual([long.length, true, true, true]);
  expect(gather(s.log, [], new Map([[cut.id, long]])).own).toEqual([entry(long, { id: cut.id, after: "#0" })]);

  const t = session();
  const { id } = say(t, long);
  expect(t.log.own).toEqual([entry("", { id, sum: idOf(long), isShown: true, isGone: true })]);
  expect(gather(t.log, t.talk).own).toEqual([entry(long, { id, isShown: true })]);
  expect(gather(t.log, []).gone).toBe(1);

  const u = session();
  const masked = say(u, "the key is [redacted]", { sum: idOf("the key is k-1"), isMasked: true }, "the key is k-1");
  expect(gather(u.log, u.talk).own).toEqual([entry("the key is k-1", { id: masked.id, isShown: true })]);
});

test("the record lets go first of what the transcript has, and of a name only when there are too many", SLOW, () => {
  const s = session();
  interject(s, `A rule that only the record has. ${"x".repeat(2000)}`);
  const said = Array.from({ length: 1000 }, (_, i) => say(s, `Message ${i}: ${"y".repeat(100)}`).text);
  expect(JSON.stringify(s.log).length < STATE_CHARS).toBe(true);
  expect(s.log.own[0]!.tail).toBeUndefined();
  const { own, gone, speakers } = gather(s.log, s.talk);
  expect(gone).toBe(0);
  expect(own.map(e => e.text).filter(t => t.startsWith("Message"))).toEqual(said);
  // The oldest rows have no name in the record any more: nobody vouches for them.
  expect([speakers.get(0)?.label, speakers.get(999)?.label]).toEqual(["USER?", "USER"]);
});

test("too many short messages for the record are not lost: the transcript has them, and the first keeps its name", SLOW, () => {
  const s = session();
  say(s, "Fix the parser");
  for (let i = 0; i < 900; i++) {
    s.talk.push(agent(`Step ${i} is done.`));
    say(s, "go on");
  }
  expect(JSON.stringify(s.log).length < STATE_CHARS).toBe(true);
  const { own, gone, speakers } = gather(s.log, s.talk);
  expect([s.log.gone, gone, own.length]).toEqual([0, 0, 901]);
  expect([speakers.get(0)?.label, speakers.get(2)?.label, speakers.get(1800)?.label]).toEqual(["USER", "USER?", "USER"]);
});

test("property: the record stays within what the engine takes and in order, and loses nothing that the transcript has", SLOW, () => {
  for (let seed = 1; seed <= 6; seed++) {
    const roll = dice(seed);
    const s = session();
    const said: string[] = [];
    for (let i = 0; i < 30; i++) {
      const text = `${i} ${randomText(roll, roll(3) ? 300 : 12_000)}`;
      said.push(text);
      if (roll(2)) say(s, text); else interject(s, text);
      if (JSON.stringify(s.log).length > STATE_CHARS) throw new Error(`seed ${seed}, message ${i}: ${JSON.stringify(s.log).length}`);
    }
    const { own, gone, speakers } = gather(s.log, s.talk);
    if (own.length + gone !== said.length) throw new Error(`seed ${seed}: ${own.length} + ${gone}`);
    const at = own.map(e => said.findIndex(t => idOf(t) === e.sum));
    if (at.some((n, i) => n < 0 || (i && n <= at[i - 1]!))) throw new Error(`seed ${seed}: order ${at}`);
    s.talk.forEach((m, i) => { if (speakers.get(i)?.text !== m.text || speakers.get(i)?.label !== "USER") throw new Error(`seed ${seed}: row ${i}`); });
    if (HALF.test(own.map(body).join("\n"))) throw new Error(`seed ${seed}: half a character`);
  }
});

test("the record that comes back from the engine is checked", () => {
  expect(restored(undefined)).toEqual(emptyLog());
  const odd = {
    own: [entry("ok"), { text: "no id" }, null, { id: "a", sum: "b", text: "x", tail: "y" }], others: ["a", 1], notices: ["old form", { id: "1", text: "t" }], round: "3", gone: -1, card: 7,
    log: null, tracker: [{ text: "t" }], applied: [1, "a"], running: [{ tool: "Bash" }, { tool: "Bash", tool_use_id: "b", input: {}, text: "" }], count: 4,
  };
  expect(restored(odd)).toEqual({ ...emptyLog(), own: [entry("ok")], others: ["a"], notices: [{ id: "1", text: "t" }], applied: ["a"], running: [{ tool: "Bash", tool_use_id: "b", input: {}, text: "" }] });
});

// ---- from one compaction to the next

test("a change made twice is made once", () => {
  const changes = [withEntry(entry("one", { id: "a" })), withOthers(["b"]), withNotices([{ id: "1", text: "done" }])];
  const once = changes.reduce((log, c) => c(log), emptyLog());
  for (const c of changes) expect(c(once)).toBe(once);
});

test("a prompt that arrives while the compaction runs is kept behind the log, and found again by its text", () => {
  const s = session();
  say(s, "The brief.");
  const before = s.log;
  const { id } = say(s, "yes");
  expect(since(s.log, before).map(e => e.id)).toEqual([id]);
  const { own } = gather(before, s.talk.slice(0, 1));
  const after = carry(s.log, before, { ...nothing, own, card: "/cards/1.md", tracker: [{ text: "t", status: "pending" }] }, "the log");
  expect(after.own).toEqual([entry("The brief.", { id: own[0]!.id }), entry("yes", { id, isUnplaced: true })]);
  // What the card has whole is saved, and the record knows where.
  const saved = carry(before, before, { ...nothing, own: [{ ...own[0]!, isUnsaved: true }], card: "/cards/1.md", inCard: new Set([0]) }, "");
  expect(saved.own).toEqual([entry("The brief.", { id: own[0]!.id, card: "/cards/1.md" })]);
  expect([after.card, after.log, after.round]).toEqual(["/cards/1.md", idOf("the log"), 1]);
  // Its row can have another name by then. One that has none is the person's all the same.
  const talk = [user("A summary."), user(`${LOG_PREFIX} the log`), user("yes")];
  expect(gather(after, talk).unseen).toEqual([0]);
  expect(texts(gather(after, []).own)).toEqual(["The brief.", "yes"]);
  // Without a card of its own, a compaction leaves the last one named.
  expect(carry(s.log, { ...before, card: "" }, { ...nothing, own }, "").card).toBe("");
});

test("a message that a compaction found before the host's word on it was recorded is the person's once that is there", () => {
  const s = session();
  say(s, "Start.");
  const before = s.log;
  const late = user("Push it.");
  s.talk.push(late);
  const { own } = gather(before, s.talk);
  expect(own.map(e => e.unverified)).toEqual([undefined, true]);
  const word = entry("Push it.", { id: rowId(late.handle), isShown: true });
  const all = [["Start.", undefined], ["Push it.", undefined]];
  const told = (some: readonly Entry[]) => some.map(e => [e.text, e.unverified]);
  // It comes while the compaction runs, or after that.
  const now = withEntry(word)(before);
  expect(told(confirmed(own, now))).toEqual(all);
  expect(told(carry(now, before, { ...nothing, own }, "").own)).toEqual(all);
  expect(told(withEntry(word)(carry(before, before, { ...nothing, own }, "")).own)).toEqual(all);
  // No other text gets the host's word that way.
  expect(told(confirmed(own, withEntry({ ...word, sum: idOf("Do not push it.") })(before)))[1]).toEqual(["Push it.", true]);
});

test("a message that the transcript has with other spaces is given as it was typed, also where the record does not know of that", () => {
  const code = "Keep this as it is:\ndef f():\n    return 1";
  const m = user(code.replace(/\n +/g, "\n"));
  const { own } = gather({ ...emptyLog(), own: [entry(code, { id: rowId(m.handle), isShown: true })] }, [m]);
  expect(texts(own)).toEqual([code]);
  const { text } = render(own, new Map([[0, 0]]));
  expect(text).toContain(`\n${code}`);
  expect(text).not.toContain("follows below, verbatim");
});

test("of what the transcript lacks, the record lets go first of what a file has", () => {
  const more = { isUnsaved: true as const };
  const notes = Array.from({ length: 620 }, (_, i) => entry(`Note ${i}. ${"It is about the parser. ".repeat(6)}`, { id: `t${i}`, isFiled: true, ...more }));
  const own = packed({ ...emptyLog(), own: [entry("Start.", { id: "s", ...more }), entry("Stage only.", { id: "r", ...more }), ...notes] }).own;
  expect(own.length < notes.length).toBe(true);
  expect(texts(own).slice(0, 2)).toEqual(["Start.", "Stage only."]);
});

test("an older compaction leaves the record of a newer one alone", () => {
  const s = session();
  say(s, "one");
  const newer = carry(s.log, s.log, { ...nothing, own: s.log.own, card: "/cards/newer.md" }, "newer");
  expect(carry(newer, s.log, { ...nothing, own: s.log.own, card: "/cards/older.md" }, "older")).toBe(newer);
});

test("a message that stays in the conversation is found behind the log, though its row has a new name and others read the same", () => {
  const s = session();
  say(s, "The brief.");
  interject(s, "yes");
  relay(s, "yes");
  say(s, "yes");
  const { text } = compacted(s, 2);
  expect(text).toContain(`[1]\nThe brief.\n\n[2]\nyes\n\n[3] (id 1=${idOf("yes")}) follows below, verbatim`);
  expect(s.log.own.map(e => e.below)).toEqual([undefined, undefined, 1]);
  const { own, hosts, places, unseen } = gather(s.log, s.talk);
  expect(texts(own)).toEqual(["The brief.", "yes", "yes"]);
  expect([[...hosts], [...places], unseen]).toEqual([[2], [[3, [2]]], [0, 1]]);
});

test("only what a compaction itself wrote stands before its log; the same words elsewhere are somebody's text", () => {
  const s = session();
  say(s, "The brief.");
  const { text } = compacted(s);
  const t = session();
  say(t, "What does this mean?");
  say(t, text);
  expect(texts(gather(t.log, t.talk).own)).toEqual(["What does this mean?", text]);
  // The pointer that a built-in summary is followed by belongs to it too.
  say(s, "Go on.");
  s.talk.splice(2, 0, user(`${POINTER_PREFIX}/cards/1.md. Continue the work from it.`));
  expect(texts(gather(s.log, s.talk).own)).toEqual(["The brief.", "Go on."]);
});

const WORDS = ["yes", "no", "Go on.", "Never touch vendor/, and keep the old names in place."];

test("property: whatever comes in between, the log has the person's messages in the order they were said, each once", SLOW, () => {
  for (let seed = 1; seed <= 80; seed++) {
    const roll = dice(seed);
    // Every second session is on a host that loses the record with the process.
    const isLost = seed % 2 === 0;
    const s = session();
    const said: string[] = [];
    for (let round = 0; round < 6; round++) {
      const isAlone = isLost && round > 0;
      for (let k = roll(9); k > 0; k--) {
        const text = roll(3) ? WORDS[roll(WORDS.length)]! : randomText(roll, 200);
        const what = roll(6);
        if (what === 0) interject(s, text);
        else if (what === 1) choose(s, `"Which?"="${WORDS[roll(3)]}"`);
        else if (what === 2 && !isLost) { relay(s, text); continue; } else if (what === 3) {
          // Said while segue was not there; the next message is on the record again.
          s.talk.push(user(text));
          said.push(text);
          say(s, "And back.");
          said.push("And back.");
          continue;
        } else say(s, text);
        said.push(what === 1 ? s.log.own.at(-1)!.text : text);
        if (roll(2)) s.talk.push(agent(`Done with ${k}.`));
      }
      const base = round ? 2 : 0;
      const n = roll(Math.min(5, s.talk.length - base) + 1);
      const talk = s.talk;
      const { joined, text } = compacted(s, n);
      const where = `seed ${seed}, round ${round}${isAlone ? ", no record" : ""}`;
      if (joined.gone || JSON.stringify(texts(joined.own)) !== JSON.stringify(said)) throw new Error(`${where}: ${JSON.stringify([joined.gone, texts(joined.own), said])}`);
      talk.forEach((m, at) => {
        if (at < base || m.role !== "user") return;
        const who = joined.speakers.get(at);
        if (m.by === "person" ? who?.text !== m.text : who || !joined.hosts.has(at)) throw new Error(`${where}: place ${at}, ${JSON.stringify([m, who])}`);
      });
      const read = parse(text);
      if (read.length !== said.length) throw new Error(`${where}: ${read.length} of ${said.length} read back`);
      if (isLost) s.log = emptyLog();
    }
  }
});

test("property: a rule said once outlives any number of compactions, and nothing is counted twice", SLOW, () => {
  for (let seed = 1; seed <= 6; seed++) {
    const roll = dice(seed);
    const rule = `Leave src/frozen-${seed}.ts alone.`;
    const s = session();
    say(s, "Rework the importer in eight parts.");
    interject(s, rule);
    let count = 2;
    for (let round = 0; round < 15; round++) {
      for (let k = roll(4); k > 0; k--, count++) (roll(2) ? say : interject)(s, randomText(roll, 3000));
      const { joined, text } = compacted(s, roll(3) && Math.min(roll(4), s.talk.length - (round ? 2 : 0)), "/cards/1.md");
      const where = `seed ${seed}, round ${round}`;
      if (joined.own.length + joined.gone !== count) throw new Error(`${where}: ${joined.own.length} + ${joined.gone} of ${count}`);
      if (!text.includes(rule)) throw new Error(`${where}: the rule is gone`);
      if (![text, ...s.talk.slice(2).map(m => m.text)].some(t => t.includes("Rework the importer in eight parts."))) throw new Error(`${where}: the task is gone`);
      if (text.length > LOG_CHARS + 1200) throw new Error(`${where}: ${text.length} chars`);
    }
  }
});

// ---- the log as text

test("the longest messages are cut first, a short rule never", () => {
  const rules = Array.from({ length: 30 }, (_, i) => `Rule ${i}: keep file ${i} as it is.`);
  const page = (c: string) => `${c}-START ${c.repeat(20_000)} ${c}-END`;
  const own = [page("a"), ...rules, page("b")].map(text => entry(text));
  const kept = fitted(own, LOG_CHARS, i => (i ? "" : "/cards/1.md"));
  expect(kept.length).toBe(own.length);
  expect(texts(kept).slice(1, -1)).toEqual(rules);
  for (const [e, c] of [[kept[0]!, "a"], [kept.at(-1)!, "b"]] as [Entry, string][]) {
    expect(body(e).startsWith(`${c}-START`) && body(e).endsWith(`${c}-END`)).toBe(true);
    const cut = `${page(c).length} chars, the middle is cut${c === "a" ? ", whole in /cards/1.md" : ""}`;
    expect([header(e, 1), header(e, 1, { hasId: true })]).toEqual([`[1] (${cut})`, `[1] (${cut} · id ${e.sum})`]);
  }
});

test("when even short messages are too many, the oldest go, but not the first, and the log says where they are", () => {
  const own = Array.from({ length: 900 }, (_, i) => entry(`Message number ${i} is a line of about sixty characters, ok.`));
  const { text, lacks } = render(own, nowhere, { card: "/cards/2.md", inCard: new Set(own.keys()) });
  expect(text).toContain("[1]\nMessage number 0 ");
  expect(text).toContain("[900]\nMessage number 899 ");
  const last = Number(text.match(/ Messages that no longer fit here: 2 to (\d+) in \/cards\/2\.md\./)?.[1]);
  expect(text).not.toContain(`[${last}]\n`);
  expect(text).toContain(`[${last + 1}]\nMessage number ${last} `);
  expect([lacks[0], lacks.at(-1), lacks.length]).toEqual([2, last, last - 1]);
  // The numbers go on counting those that an earlier compaction let go.
  const later = render(own, nowhere, { gone: 5, card: "/cards/2.md", inCard: new Set(own.keys()), hasCards: true });
  expect(later.text).toContain("[905]\nMessage number 899 ");
  expect(later.text).toContain(` Messages that no longer fit here: 2 to 6 in the cards before /cards/2.md; 7 to ${last + 5} in /cards/2.md.`);
});

test("the log does not send the reader to a card that has nothing of what is missing", () => {
  const own = Array.from({ length: 900 }, (_, i) => entry(`Message number ${i} is a line of about sixty characters, ok.`, { isUnsaved: true }));
  expect(render(own, nowhere).text).toMatch(/ Messages that no longer fit here: 2 to \d+ whole in no card\./);
  expect(render([entry("one")], nowhere, { gone: 1 }).text).toContain(" Messages that no longer fit here: 2 in no card.");
  expect(render([entry("one")], nowhere, { gone: 3, hasCards: true }).text).toContain(" Messages that no longer fit here: 2 to 4 in the cards before this compaction.");
  expect(render([entry("one")], nowhere).text).not.toContain("no longer fit here");
  // The record has only the ends of a page, and knows the card that has all of it.
  const page = fitted([entry("0123456789".repeat(5_000))], 2_000, () => "/cards/1.md");
  const later = render([own[0]!, ...page, ...own.slice(1)], nowhere, { card: "/cards/2.md", hasCards: true });
  expect(later.text).toMatch(/ Messages that no longer fit here: 2 in the cards before \/cards\/2\.md; 3 to \d+ whole in no card\./);
  expect([ranges([4]), ranges([5, 4]), ranges([2, 3, 4, 9, 12, 13])]).toEqual(["4", "4 to 5", "2 to 4, 9 and 12 to 13"]);
});

test("without the record too, the person's reply is not found in somebody else's that reads the same", () => {
  const s = session();
  say(s, "The brief.");
  s.talk.push(agent("Publish now?"));
  relay(s, "yes");
  s.talk.push(agent("Run the tests only?"));
  say(s, "yes", { to: "Run the tests only?" });
  compacted(s, 4);
  const said = (talk: Message[]) => [...gather(emptyLog(), talk).speakers].map(([at, x]) => [at, x.label, x.text]);
  // The log says which message behind it is the person's.
  expect(said(s.talk)).toEqual([[3, "USER?", "yes"], [5, "USER", "yes"]]);
  // Where the host has moved the messages since, nobody can say which of the two it was.
  expect(said([...s.talk.slice(0, 2), ...s.talk.slice(3)])).toEqual([[2, "USER?", "yes"], [4, "USER?", "yes"]]);
  // With one that reads like it there is no doubt.
  expect(said([...s.talk.slice(0, 2), ...s.talk.slice(4)])).toEqual([[3, "USER", "yes"]]);
});

test("a message that stays in the conversation is named, not repeated; one sent meanwhile says so", () => {
  const late = [entry("Typed into the turn that the compaction interrupted."), entry("One more thing.", { isUnplaced: true })];
  const { text, lacks } = render([entry("The brief."), entry("The last prompt."), ...late], new Map([[1, 0]]), { late: 2 });
  expect(text).toContain("[1]\nThe brief.");
  expect(text).toContain(`[2] (id 0=${idOf("The last prompt.")}) follows below, verbatim`);
  expect(text).not.toContain("The last prompt.");
  expect(text).toContain("[3] (sent while the compaction ran)\nTyped into the turn that the compaction interrupted.");
  expect(text).toContain("[4] (sent while the compaction ran; it also comes as a message of its own)\nOne more thing.");
  expect(lacks).toEqual([]);
  // The next compaction finds the last one as a message, and does not count it a second time. The one before it stands
  // nowhere else.
  expect(parse(text).map(p => [p.n, p.e.text, p.isBelow])).toEqual([
    [1, "The brief.", undefined], [2, "", true], [3, "Typed into the turn that the compaction interrupted.", undefined],
  ]);
});

test("the log names the cut messages that the card has whole", () => {
  const page = (c: string) => entry(`${c}-START ${c.repeat(20_000)} ${c}-END`);
  const { text, lacks } = render([page("a"), entry("a rule"), page("b")], nowhere, { card: "/cards/1.md", inCard: new Set([0, 1]) });
  expect(lacks).toEqual([1]);
  expect(text.split("whole in /cards/1.md").length).toBe(2);
});

test("of the messages that no card has whole the log says how much it has", () => {
  const page = (c: string) => entry(`${c}-START ${c.repeat(20_000)} ${c}-END`);
  // The third is whole in an earlier card, which its own entry names.
  const older = fitted([page("c")], 15_000, () => "/cards/1.md");
  const { text, lacks, short } = render([page("a"), page("b"), ...older], nowhere, { card: "/cards/2.md", inCard: new Set([0]) });
  expect(lacks).toEqual([1]);
  expect([...short.keys()]).toEqual([2]);
  expect(short.get(2)).toBe(text.split("\n\n[2] ")[1]!.split("\n\n[3] ")[0]!.split("\n").slice(1).join("\n").length);
  // One that does not fit at all is there with nothing.
  const many = render(Array.from({ length: 900 }, (_, i) => entry(`Message number ${i} is a line of about sixty characters, ok.`)), nowhere);
  expect([many.short.get(1), many.short.get(2), many.short.get(900)]).toEqual([undefined, 0, undefined]);
});

test("a cut leaves both ends and never half a character", () => {
  expect(startOf("ab🙂cd", 3)).toBe("ab");
  expect(startOf("ab🙂cd", 4)).toBe("ab🙂");
  expect(endOf("ab🙂cd", 3)).toBe("cd");
  expect(endOf("ab🙂cd", 4)).toBe("🙂cd");
  expect(startOf("🙂", 0) + endOf("🙂", 0) + startOf("🙂", 1) + endOf("🙂", 1)).toBe("");
});

test("property: any log fits its budget, in order, in valid characters, with nothing cut that is shorter than a cut message", SLOW, () => {
  for (let seed = 1; seed <= 40; seed++) {
    const roll = dice(seed);
    const own = Array.from({ length: 1 + roll(120) }, () => entry(randomText(roll, roll(8) ? 200 : 9000)));
    const budget = 2000 + roll(20_000);
    const card = roll(2) ? "/home/u/.claude/handoffs/2026-10-04-161207-01234567.md" : "";
    const kept = fitted(own, budget, () => card);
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

test("property: a log cut again and again keeps both ends, the true length and one marker", SLOW, () => {
  for (let seed = 1; seed <= 30; seed++) {
    const roll = dice(seed);
    const whole = randomText(roll, 12_000);
    let own: Entry[] = [entry(whole), entry("a rule")];
    for (let budget = 9000; budget > 400; budget -= 200 + roll(900)) own = fitted(own, budget, () => `/cards/${budget}.md`);
    const [e, rule] = own as [Entry, Entry];
    expect(rule).toEqual(entry("a rule"));
    if (e.tail === undefined) continue;
    expect(e.size).toBe(whole.length);
    expect(whole.startsWith(e.text) && whole.endsWith(e.tail || "")).toBe(true);
    // One marker, the last cut's, whatever such lines the text has itself.
    expect(body(e)).toBe(`${e.text}\n… [${whole.length - e.text.length - e.tail.length} chars cut] …\n${e.tail}`);
  }
});

const readBack = (text: string) => parse(text).map(p => p.e);
const asRead = (own: readonly Entry[]) => own.map((e, i) => ({ ...e, id: `#${i + 1}` }));

test("the log is read back from the conversation where the engine keeps no record", () => {
  const own: Entry[] = [
    entry("The brief,\n\nin two paragraphs."),
    entry("yes", { to: "Shall I 'rename' it (all of it)?" }),
    entry("BEGIN", { sum: idOf("BEGINxEND"), tail: "END", size: 4000, card: "/home/u/my cards/2026-10-04-161207-01234567.md" }),
    entry("via a socket", { unverified: true }),
    entry("the key is [redacted]", { sum: idOf("the key is k-1"), isMasked: true }),
    entry("only my words", { isPart: true }),
    entry("The last prompt."),
  ];
  const { text } = render(own, new Map([[6, 0]]), { card: "/c.md" });
  expect(text.startsWith(LOG_PREFIX)).toBe(true);
  expect(readBack(text)).toEqual([...asRead(own.slice(0, 6)), { ...entry("The last prompt."), id: "#7", text: "", below: 0 }]);

  // A process that has only the conversation: the log has what came before it, and nobody vouches for what was said since.
  const talk = [user(`${SUMMARY_PREFIX} …`), user(text), user("The last prompt."), agent("Done."), user("Now the release notes for all of it, please.")];
  const joined = gather(emptyLog(), talk);
  expect(joined.own.map(e => ({ ...e, id: "" }))).toEqual([
    ...own.slice(0, 6), entry("The last prompt.", { isShown: true, below: 0 }), entry("Now the release notes for all of it, please.", { isShown: true, isUnsaved: true, unverified: true }),
  ]);
  expect([[...joined.speakers.keys()], joined.gone]).toEqual([[2, 4], 0]);

  // A command stands in the transcript in wrappers of its own: what comes back is what was typed.
  const command = "<command-message>review</command-message>\n<command-name>/review</command-name>\n<command-args>src</command-args>";
  const kept = render([entry("The brief."), entry("/review src", { to: "ok" })], new Map([[1, 0]])).text;
  const back = gather(emptyLog(), [user(`${SUMMARY_PREFIX} …`), user(kept), user(command), agent("Done.")]);
  expect(back.own.map(e => [e.text, e.unverified])).toEqual([["The brief.", undefined], ["/review src", undefined]]);
});

test("a log that is not the record's: what both have counts once, and what only the record has is not lost", () => {
  const s = session();
  say(s, "The brief.");
  interject(s, "Typed while the turn ran.");
  say(s, "Leave the fixtures alone.");
  const then = s.log;
  say(s, "Said on the other host.");
  compacted(s);
  // Back on this one, which knows nothing of the last two.
  s.log = then;
  say(s, "Back again.");
  const { own, gone } = gather(s.log, s.talk);
  expect([texts(own), gone]).toEqual([["The brief.", "Typed while the turn ran.", "Leave the fixtures alone.", "Said on the other host.", "Back again."], 0]);
  // What a new process heard first, while a turn ran, comes after all that the log has.
  s.log = emptyLog();
  s.talk.pop();
  interject(s, "Stop.");
  expect(texts(gather(s.log, s.talk).own)).toEqual(["The brief.", "Typed while the turn ran.", "Leave the fixtures alone.", "Said on the other host.", "Stop."]);
});

test("a message is in the log to the letter, also with lines like the log's own, and is read back as it was", () => {
  const list = "Keep all of these:\n\n[2] RFC 9110\n\n[3]\n\n[4] (id 1a) follows below, verbatim\n\n[5] (answers: \"x\" · 1 lines)\n\nAnd the last line.";
  const own = [entry(list), entry("yes", { to: "one · 3 lines" }), entry("the last one")];
  const { text } = render(own, nowhere);
  expect(text).toContain(`\n\n[1] (11 lines)\n${list}\n\n[2] (answers: "one · 3 lines")\nyes\n\n[3]\nthe last one`);
  expect(readBack(text)).toEqual(asRead(own));
});

test("property: reading the log back gives every message as it is there, whatever lines it has", SLOW, () => {
  for (let seed = 1; seed <= 60; seed++) {
    const roll = dice(seed);
    // Every second log is too long, so that its longest messages are cut.
    const own = Array.from({ length: 1 + roll(12) }, () => entry(randomText(roll, seed % 2 ? 400 : 6000)));
    const { text } = render(own, nowhere);
    const kept = numbered(own, fitted(own, LOG_CHARS), 0).map(({ e, n }) => ({ ...e, id: `#${n}` }));
    for (const e of kept) if (!text.includes(`\n${body(e)}`)) throw new Error(`seed ${seed}: not to the letter`);
    const read = readBack(text);
    if (JSON.stringify(read) !== JSON.stringify(kept)) throw new Error(`seed ${seed}: ${JSON.stringify(read).slice(0, 300)}`);
  }
});
