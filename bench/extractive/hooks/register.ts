// The control arm of the benchmark: a compaction without a model. It keeps what string code can keep: every message
// the person wrote, one line per tool call with the end of its output, and the last answers. If a model-written
// summary does not beat this, the model call buys nothing.
const TOTAL = 24_000;
const TAIL = 300;

const line = s => String(s || "").replace(/\s+/g, " ").trim();
const PREFIX = "This session is being continued from a previous conversation that ran out of context.";

export function register(on) {
  on("session.compact", async ($, e, next) => {
    if (e.agentId || e.trigger === "precompute") return await next(e);
    const rows = [];
    for (const m of e.messages) {
      const text = (m.text || "").trim();
      if (m.role === "user" && text) {
        // The previous output of this hook is carried on as it is, without its heading.
        rows.push(text.startsWith(PREFIX) ? { keep: true, text: text.split("\n").slice(2).join("\n") } : { keep: true, text: "PERSON: " + text });
      }
      if (m.role === "assistant" && text) rows.push({ text: "AGENT: " + text });
      for (const u of m.toolUses || []) {
        const out = line(u.text);
        rows.push({ text: `TOOL ${u.tool} ${line(JSON.stringify(u.input)).slice(0, 200)} -> ${out.length > TAIL ? "… " + out.slice(-TAIL) : out}` });
      }
    }
    // The person's words always stay; the rest is kept from the newest back while it fits.
    let left = TOTAL - rows.filter(r => r.keep).reduce((n, r) => n + r.text.length, 0);
    for (const r of [...rows].reverse()) {
      if (r.keep) continue;
      if (r.text.length <= left) { r.keep = true; left -= r.text.length; } else left = 0;
    }
    const body = rows.filter(r => r.keep).map(r => r.text).join("\n");
    return { messages: [{ role: "user", text: `${PREFIX} What follows is an extract of it, oldest first, made without a model.\n\n${body}`, toolUses: [] }] };
  });
}
