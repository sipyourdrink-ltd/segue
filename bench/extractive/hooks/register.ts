// The control arm of the benchmark: a compaction without a model. It keeps what string code can keep: every message
// the person wrote, one line per tool call with the end of its output, and the last answers. If a model-written
// summary does not beat this, the model call buys nothing. The person's messages are always kept; what is left of the
// budget goes to the other lines, newest first, those of earlier extracts included.
const TOTAL = 24_000;
const TAIL = 300;

const line = s => String(s || "").replace(/\s+/g, " ").trim();
const PREFIX = "This session is being continued from a previous conversation that ran out of context.";
const MADE = "What follows is an extract of it, oldest first, made without a model.";
const ROW = /\n(?=(?:PERSON:|AGENT:|TOOL) )/;

export function register(on) {
  on("session.compact", async ($, e, next) => {
    if (e.agentId || e.trigger === "precompute") return await next(e);
    const rows = [];
    for (const m of e.messages) {
      const text = (m.text || "").trim();
      if (m.role === "user" && text) {
        // The previous extract is taken apart again, so that its lines compete for the budget with the new ones.
        if (text.startsWith(PREFIX) && text.includes(MADE)) {
          for (const t of text.slice(text.indexOf(MADE) + MADE.length).trim().split(ROW)) rows.push({ keep: t.startsWith("PERSON: "), text: t });
        } else rows.push({ keep: true, text: text.startsWith(PREFIX) ? text : "PERSON: " + text });
      }
      if (m.role === "assistant" && text) rows.push({ text: "AGENT: " + text });
      for (const u of m.toolUses || []) {
        const out = line(u.text);
        rows.push({ text: `TOOL ${u.tool} ${line(JSON.stringify(u.input)).slice(0, 200)} -> ${out.length > TAIL ? "… " + out.slice(-TAIL) : out}` });
      }
    }
    // The person's words always stay; the rest is kept from the newest back while it fits.
    let left = TOTAL - rows.filter(r => r.keep).reduce((n, r) => n + r.text.length + 1, 0);
    for (const r of [...rows].reverse()) {
      if (r.keep) continue;
      if (r.text.length + 1 <= left) { r.keep = true; left -= r.text.length + 1; } else left = 0;
    }
    const body = rows.filter(r => r.keep).map(r => r.text).join("\n");
    return { messages: [{ role: "user", text: `${PREFIX} ${MADE}\n\n${body}`, toolUses: [] }] };
  });
}
