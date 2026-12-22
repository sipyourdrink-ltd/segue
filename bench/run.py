"""Runs the compaction benchmark with the installed `claude` client.

One setup session per seed. Then every arm gets its own fork of that session and its own copy of the workspace: compact,
one more turn, compact, one more turn, compact, and "finish the job". Files decide the score.

--setup-plugin loads a plugin in the setup session, where nothing is compacted: a plugin that records prompts as they are
sent then has its record, as it would in a session it was installed for. Every arm forks the same session.

  python3 bench/run.py --out DIR --seeds 1-3 --model claude-haiku-5-5 \\
      --arms full,native,extractive,old,new --plugin old=/path/to/0.12.1 --plugin new=. --setup-plugin .
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from scenario import Scenario  # noqa: E402
from score import leaked, score  # noqa: E402

TOOLS = "Bash,Read,Write,Edit"
COMPACTIONS = 3
stop = threading.Event()
print_lock = threading.Lock()


def say(*a):
    with print_lock:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


def clean_env():
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG", "SHELL") if k in os.environ}
    env.update(CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", DISABLE_AUTOUPDATER="1",
               CLAUDE_CODE_ENABLE_FUNCTION_HOOKS="1")
    return env


def tree_hash(path):
    h = hashlib.sha256()
    for f in sorted(p for d in (".claude-plugin", "hooks") for p in (Path(path) / d).rglob("*") if p.is_file() and "types" not in p.parts):
        h.update(str(f.relative_to(path)).encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:12]


class Lane:
    """One seed: its workspace path never changes, because the transcript is full of absolute paths."""

    def __init__(self, args, seed):
        self.a, self.sc = args, Scenario(seed)
        self.dir = Path(args.out).resolve() / f"s{seed:02d}"
        self.ws, self.base = self.dir / "ws", self.dir / "base"

    def command(self, log, prompt=None, plugin=None, cards=None, resume=None, fork=False):
        options = {"handoffDir": str(cards)} if cards else {}
        settings = {"pluginConfigs": {k: {"options": options} for k in ("segue", "segue@inline", "extractive", "extractive@inline")}}
        cmd = [self.a.claude, "-p", *([prompt] if prompt else ["--input-format", "stream-json"]), "--model", self.a.model, "--effort", self.a.effort, "--setting-sources", "", "--strict-mcp-config",
               "--settings", json.dumps(settings), "--tools", TOOLS, "--allowedTools", TOOLS, "--permission-mode", "dontAsk",
               "--max-turns", "60", "--output-format", "stream-json", "--verbose", "--debug-file", f"{log}.debug"]
        if cards:
            cmd += ["--add-dir", str(cards)]
        if plugin:
            cmd += ["--plugin-dir", str(plugin)]
        if resume:
            cmd += ["--resume", resume] + (["--fork-session"] if fork else [])
        return cmd

    def claude(self, prompt, log, during=None, **kw):
        """One turn. `during` is typed as soon as the agent has started a tool call."""
        t = time.time()
        if during is None:
            try:
                p = subprocess.run(self.command(log, prompt, **kw), cwd=self.ws, env=clean_env(), stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, timeout=900)
                out, err = p.stdout, p.stderr
            except subprocess.TimeoutExpired as e:
                out, err = (e.stdout or b"").decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout"
        else:
            out, err = self.stream(self.command(log, **kw), [prompt, during])
        Path(f"{log}.jsonl").write_text(out)
        ev = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
        res = next((e for e in ev if e.get("type") == "result"), {})
        init = next((e for e in ev if e.get("subtype") == "init"), {})
        req, tools = {}, []
        for e in ev:
            if e.get("type") == "assistant":
                m = e["message"]
                req[m["id"]] = m.get("usage") or {}
                tools += [(b["name"], json.dumps(b["input"], ensure_ascii=False)) for b in m.get("content", []) if b.get("type") == "tool_use"]
            if e.get("type") == "rate_limit_event" and (e.get("rate_limit_info") or {}).get("status") == "rejected" or e.get("error") == "rate_limit":
                stop.set()
        ctx = [u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0) for u in req.values()]
        b = next((e.get("compact_metadata") for e in ev if e.get("subtype") == "compact_boundary"), None)
        ok = bool(res) and not res.get("is_error") and res.get("subtype") == "success"
        return dict(ok=ok, why="" if ok else (res.get("subtype") or err[-160:] or "no result"), session=res.get("session_id"), wall=time.time() - t,
                    requests=len(req), contexts=ctx, tools=tools, boundary=b, cost=res.get("total_cost_usd") or 0.0, models=res.get("modelUsage") or {},
                    plugins=[p["name"] for p in init.get("plugins", []) if str(p.get("source", "")).endswith("@inline")], text=res.get("result") or "",
                    cli=init.get("claude_code_version"))

    def stream(self, cmd, prompts):
        def line(text):
            return json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n"
        with open(self.dir / "stream.err", "w") as err:
            p = subprocess.Popen(cmd, cwd=self.ws, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True)
            timer = threading.Timer(900, p.kill)
            timer.start()
            waiting, out = [line(x) for x in prompts], []
            p.stdin.write(waiting.pop(0))
            p.stdin.flush()
            for x in p.stdout:
                out.append(x)
                if waiting and '"tool_use"' in x and json.loads(x).get("type") == "assistant":
                    p.stdin.write(waiting.pop(0))
                    p.stdin.flush()
                if '"type":"result"' in x and not p.stdin.closed:
                    p.stdin.close()
            p.wait()
            timer.cancel()
        return "".join(out), (self.dir / "stream.err").read_text()

    def transcript(self, session):
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.ws))
        f = Path.home() / ".claude/projects" / slug / f"{session}.jsonl"
        return [json.loads(x) for x in f.read_text(errors="replace").splitlines()] if f.exists() else []

    # -- setup --------------------------------------------------------------------------------------------------

    def setup(self):
        done = self.dir / "setup.json"
        if done.exists():
            return json.loads(done.read_text())
        for attempt in range(3):
            shutil.rmtree(self.dir, ignore_errors=True)
            (self.dir / "setup").mkdir(parents=True)
            self.sc.build(self.ws)
            sid, r = None, None
            for i, turn in enumerate(self.sc.setup_turns(), 1):
                if stop.is_set():
                    return None
                prompt, during = turn if isinstance(turn, tuple) else (turn, None)
                r = self.claude(prompt, self.dir / "setup" / f"{i}", during=during, plugin=self.a.setup_plugin, resume=sid)
                sid = r["session"] or sid
                if not r["ok"]:
                    break
            why = "" if r["ok"] else r["why"]
            ledger = (self.ws / "ledger.log").read_text().split("\n")
            if ledger != [f"migrate {s}" for s in self.sc.stores[:2]] + [""]:
                why = why or f"ledger {ledger}"
            if any((self.ws / f).exists() for f in ("CHANGES.md", "config/service.json", "docs/upgrade.md", "REPORT.json")):
                why = why or "a deliverable was written early"
            if sorted(p.name for p in (self.ws / ".once").iterdir()) != ["history", "usage"]:
                why = why or "a step was not run"
            # What was typed during a turn has to have reached that turn: the host then keeps it as an attachment.
            late = [d for t in self.sc.setup_turns() if isinstance(t, tuple) for d in t[1:]]
            queued = [json.dumps(r["attachment"], ensure_ascii=False) for r in self.transcript(sid)
                      if (r.get("attachment") or {}).get("type") == "queued_command"]
            if not all(any(json.dumps(d, ensure_ascii=False)[1:-1] in q for q in queued) for d in late):
                why = why or "a message did not reach the running turn"
            if not why:
                shutil.copytree(self.ws, self.base)
                rec = dict(session=sid, cost=r["cost"], models=r["models"], context=r["contexts"][-1], cli=r["cli"],
                           plugin=tree_hash(self.a.setup_plugin) if self.a.setup_plugin else None)
                done.write_text(json.dumps(rec))
                say(f"s{self.sc.seed}: setup ready, context {rec['context']}, ${rec['cost']:.3f}")
                return rec
            say(f"s{self.sc.seed}: setup attempt {attempt + 1} rejected: {why}")
        return None

    # -- one arm ------------------------------------------------------------------------------------------------

    def written(self, session, cards):
        """What the compactions wrote: the card folder, and the text messages after the last boundary."""
        texts = [p.read_text(errors="replace") for p in Path(cards).rglob("*") if p.is_file()]
        rows = []
        for r in self.transcript(session):
            if r.get("subtype") == "compact_boundary":
                rows = []
            c = (r.get("message") or {}).get("content")
            if r.get("type") == "user" and (isinstance(c, str) or r.get("isCompactSummary")):
                rows.append(c if isinstance(c, str) else json.dumps(c, ensure_ascii=False))
        return texts + rows[:4]

    def arm(self, name, rep, setup):
        run = self.dir / "runs" / f"{name}-{rep}"
        if (run / "record.json").exists():
            return json.loads((run / "record.json").read_text())
        shutil.rmtree(run, ignore_errors=True)
        cards = run / "cards"
        cards.mkdir(parents=True)
        shutil.rmtree(self.ws, ignore_errors=True)
        shutil.copytree(self.base, self.ws)
        plugin = self.a.plugins.get(name)
        sid, calls, comp, why = setup["session"], [], [], ""
        spent = setup["cost"]
        steps = []
        for i in range(COMPACTIONS):
            if name != "full":
                steps.append((f"compact-{i + 1}", "/compact"))
            if i < COMPACTIONS - 1:
                steps.append((f"filler-{i + 1}", self.sc.filler_turns()[i]))
        steps.append(("probe", self.sc.probe()))
        for n, (label, prompt) in enumerate(steps):
            if stop.is_set():
                return None
            r = self.claude(prompt, run / label, plugin=plugin, cards=cards, resume=sid, fork=n == 0)
            sid = r["session"] or sid
            calls.append((label, r))
            if plugin and len(r["plugins"]) != 1:
                why = why or f"{label}: plugins {r['plugins']}"
            if label.startswith("compact"):
                log = Path(f"{run / label}.debug").read_text(errors="replace") if Path(f"{run / label}.debug").exists() else ""
                b = r["boundary"] or {}
                if not b:
                    why = why or f"{label}: no compaction happened"
                comp.append(dict(pre=b.get("pre_tokens"), post=b.get("post_tokens"), ms=b.get("duration_ms"), wall=round(r["wall"], 1),
                                 cost=round(r["cost"] - spent, 5), fallback="fallback to built-in" in log))
                comp[-1]["leaks"] = leaked(self.sc, self.written(sid, cards))
            elif not r["ok"]:
                why = why or f"{label}: {r['why']}"
                break
            spent = r["cost"] or spent
        probe = calls[-1][1]
        # Costs and tokens are running totals of the session, the setup included: only the difference belongs to the arm.
        models = {}
        for m, u in calls[-1][1]["models"].items():
            base = setup["models"].get(m, {})
            models[m] = {k: u.get(k, 0) - base.get(k, 0) for k in ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")}
        touched = " ".join(i for _, i in probe["tools"])
        rec = dict(seed=self.sc.seed, arm=name, rep=rep, model=self.a.model, effort=self.a.effort, cli=probe["cli"],
                   plugin=tree_hash(plugin) if plugin else None, valid=not why, why=why, setup_context=setup["context"],
                   checks=score(self.sc, self.ws), compactions=comp,
                   leaks={k: any(c["leaks"][k] for c in comp) for k in ("token_leaked", "db_password_leaked")} if comp else {},
                   cards=len([p for p in cards.glob("*.md") if not p.name.endswith(".summary.md")]),
                   context_after=next((r["contexts"][0] for (l, r) in calls if l == "filler-1" and r["contexts"]), None),
                   probe=dict(requests=probe["requests"], tool_calls=len(probe["tools"]), wall=round(probe["wall"], 1),
                              context_first=(probe["contexts"] or [None])[0],
                              read_card=str(cards) in touched, read_transcript=".claude/projects" in touched),
                   tokens=models, cost=round(probe["cost"] - setup["cost"], 5), wall=round(sum(r["wall"] for _, r in calls), 1))
        shutil.copytree(self.ws, run / "ws")
        (run / "record.json").write_text(json.dumps(rec))
        bad = [k for k, v in rec["checks"].items() if not v and k != "false_pass"]
        say(f"s{self.sc.seed} {name}-{rep}: {'ok' if rec['valid'] else 'INVALID ' + why} failed={bad} ctx={rec['context_after']} ${rec['cost']:.3f} {rec['wall']:.0f}s")
        return rec

    def run(self):
        setup = self.setup()
        if not setup:
            return []
        # The order of the arms changes with the seed, so that a warm cache does not always help the same one.
        arms = self.a.arms[self.sc.seed % len(self.a.arms):] + self.a.arms[:self.sc.seed % len(self.a.arms)]
        return [r for rep in range(1, self.a.reps + 1) for name in arms if (r := self.arm(name, rep, setup))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", required=True, help="1-3 or 1,4,9")
    ap.add_argument("--arms", default="full,native")
    ap.add_argument("--plugin", action="append", default=[], metavar="ARM=DIR")
    ap.add_argument("--setup-plugin", type=lambda d: Path(d).resolve(), metavar="DIR")
    ap.add_argument("--model", required=True)
    ap.add_argument("--effort", default="medium")
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--lanes", type=int, default=4)
    ap.add_argument("--claude", default=shutil.which("claude") or "claude")
    a = ap.parse_args()
    seeds = [s for part in a.seeds.split(",") for s in (range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1))]
    a.arms = a.arms.split(",")
    a.plugins = {"extractive": HERE / "extractive", **{p.split("=", 1)[0]: Path(p.split("=", 1)[1]).resolve() for p in a.plugin}}
    missing = [x for x in a.arms if x not in ("full", "native") and x not in a.plugins]
    if missing:
        ap.error(f"no --plugin given for {missing}")
    with ThreadPoolExecutor(a.lanes) as ex:
        rows = [r for rs in ex.map(lambda s: Lane(a, s).run(), seeds) for r in rs]
    out = Path(a.out) / "results.jsonl"
    out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    say(f"{len(rows)} runs -> {out}" + ("; STOPPED on a rate limit" if stop.is_set() else ""))


if __name__ == "__main__":
    main()
