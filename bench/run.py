"""Runs the compaction benchmark with the installed `claude` client.

One setup session per seed. Then every arm gets its own fork of that session and its own copy of the workspace: five
times a compaction and a small step, and "finish the job". Files decide the score.

--setup-plugin loads a plugin in the setup session, where nothing is compacted: a plugin that records prompts as they are
sent then has its record, as it would in a session it was installed for. Every arm forks the same session.

  python3 bench/run.py --out DIR --seeds 1-3 --model claude-haiku-5-5 \\
      --arms full,native,extractive,old,new --plugin old=/path/to/0.12.1 --plugin new=. --setup-plugin .

While it runs, finished work is kept in --store under a random name; it is moved back into DIR at the end, also when the
run is stopped with Ctrl-C, SIGTERM or SIGHUP, which stops the clients too.
"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from scenario import COMPACTIONS, SETUP_SLOTS, STEP_SLOTS, Scenario  # noqa: E402
from score import DESIGN, UNSTARTED, flags, leaked, markers_in, parsed, present, score  # noqa: E402

TOOLS = "Bash,Read,Write,Edit"
ATTEMPTS = 3
TOKEN_KINDS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheCreationInputTokens")
# A change to any of these changes what a record means.
CODE = ("scenario.py", "score.py", "run.py")
# How each arm's compaction is known from what it leaves behind: the first words of the summary it installs, and the line
# the plugin writes to the debug log when it wrote that summary (`wrote`) or used the built-in one (`fell`). Segue's
# summary opens with the same words as the client's own, so its words alone do not tell them apart.
CONTINUED = "This session is being continued from a previous conversation that ran out of context."
NOTICE = r"^\S+ \[DEBUG\] \[segue\] \$\.ui\.log: segue"
MARKS = {
    "segue": dict(summary=CONTINUED + " The summary below covers",
                  wrote=NOTICE + r"(?: \[[^\]\n]*\])?: (?:(?:manual|auto) by |reusing precomputed summary)",
                  fell=NOTICE + r": (?:error, )?fallback to built-in"),
    "extractive": dict(summary=CONTINUED + " What follows is an extract of it, oldest first, made without a model.",
                       wrote=None, fell=None),
}
ROWS = ("user", "assistant", "attachment")
stop = threading.Event()
halted = threading.Event()  # stopped from outside: no client may be left at work
clients = set()
STOPS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
print_lock = threading.Lock()


def say(*a):
    with print_lock:
        print(time.strftime("%H:%M:%S"), *a, flush=True)


@contextlib.contextmanager
def client(cmd, **kw):
    """A started client, known to `halt` while it runs."""
    with subprocess.Popen(cmd, **kw) as p:
        clients.add(p)
        try:
            # One that started while the others were being stopped would not be found there.
            if halted.is_set():
                p.kill()
            yield p
        except BaseException:
            p.kill()  # leaving the block waits for it
            raise
        finally:
            clients.discard(p)


def halt(number, _):
    """A stop from outside: no further call, and no client left to go on spending. The exit runs `main`'s `finally`."""
    for s in STOPS:  # a second signal must not interrupt the way out
        signal.signal(s, signal.SIG_IGN)
    stop.set()
    halted.set()
    for p in list(clients):
        p.kill()
    sys.exit(f"stopped by {signal.Signals(number).name}")


def clean_env():
    env = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG", "SHELL") if k in os.environ}
    env.update(CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", DISABLE_AUTOUPDATER="1",
               CLAUDE_CODE_ENABLE_FUNCTION_HOOKS="1")
    return env


def tree_hash(path):
    h = hashlib.sha256()
    path = Path(path)
    for f in sorted(p for d in (".claude-plugin", "hooks") for p in (path / d).rglob("*") if p.is_file()):
        if "types" not in f.relative_to(path).parts:
            h.update(str(f.relative_to(path)).encode() + b"\0" + f.read_bytes())
    return h.hexdigest()[:12]


def plugin_id(path):
    if not path:
        return None
    meta = json.loads((Path(path) / ".claude-plugin/plugin.json").read_text())
    return dict(name=meta["name"], version=meta.get("version"), hash=tree_hash(path))


def base_model(name):
    """`claude-x[1m]` and `claude-x` are the same model."""
    return re.sub(r"\[.*?\]$", "", name or "")


STAGED = ".segue-bench-copy"  # the note in a folder that `move` made for a copy


def unstage(part):
    """Removes a folder that `move` made; the note goes last, so that one cut short is found again."""
    for p in [part, *part.rglob("*")]:
        if p.is_dir() and not p.is_symlink():
            p.chmod(0o700)  # a copy has the modes of what was copied
    for p in part.iterdir():
        if p.name != STAGED:
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    (part / STAGED).unlink(missing_ok=True)
    part.rmdir()


def move(src, dst):
    """Moves a file or folder into place; a folder that is there already takes the contents."""
    if src.is_dir() and dst.is_dir():
        for p in list(src.iterdir()):
            move(p, dst / p.name)
        src.rmdir()
    elif src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(src, dst)
        except OSError:
            # Another file system: a copy that a signal cuts short must not stand where the whole one belongs.
            part = Path(tempfile.mkdtemp(prefix=".part-", dir=dst.parent))
            tree = src.is_dir() and not src.is_symlink()  # a link goes as a link, as a rename takes it
            try:
                (part / STAGED).touch()
                shutil.copytree(src, part / dst.name, symlinks=True) if tree else shutil.copy2(src, part / dst.name, follow_symlinks=False)
                os.replace(part / dst.name, dst)
            finally:
                try:
                    unstage(part)  # nor stay beside it, where an arm could read it
                except OSError as e:
                    print(f"{part} could not be removed: {e}", file=sys.stderr)
            shutil.rmtree(src) if tree else src.unlink()


def kept_folder(args):
    """Where finished work waits while other arms run: a folder with a random name, found again by the note in it."""
    out, store = str(Path(args.out).resolve()), Path(args.store)
    for note in store.glob("*/out"):
        if note.read_text() == out:
            return note.parent
    new = store / secrets.token_hex(8)
    new.mkdir(parents=True)
    (new / "out").write_text(out)
    return new


def own_history(status, said):
    """Whether an error follows from what the arm left in its history: it is too long, or a tool call and its result no
    longer pair up. Anything that cannot be told apart from a fault outside is not counted as this."""
    if re.search(r"prompt is too long|could not be reduced below the context limit", said, re.I):
        return True
    return (status == 400 or "API Error: 400" in said) and bool(re.search(r"\btool_(use|result)", said))


def figures(cost, models):
    """The running totals a call named, by what they count. A client with nothing to report says a cost of zero and no
    models, so that zero is not a figure."""
    named = {(m, k): u[k] for m, u in (models or {}).items() for k in TOKEN_KINDS if k in u}
    if cost is not None and (models or cost):
        named["cost"] = cost
    return named


def shrank(seen, named):
    """Whether a total went down. `seen` takes the new figures."""
    down = any(v < seen.get(k, 0) - 1e-9 for k, v in named.items())
    seen.update(named)
    return down


def put(path, text):
    """Writes a file whole or not at all: a stop on the way leaves what was there before."""
    part = path.with_name(path.name + ".part")
    part.write_text(text)
    os.replace(part, path)


def contents(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in Path(root).rglob("*") if p.is_file()}


def read_turn(out, err, timed_out):
    """What one call of the client reported. `end` is ok, limit (the run's own fault), broken (nobody's) or unstarted (the
    time ran out before the client said what it had loaded)."""
    ev = []
    for x in out.splitlines():
        if x.startswith("{"):
            try:
                ev.append(json.loads(x))
            except ValueError:
                pass  # a line cut off by the timeout
    res = next((e for e in ev if e.get("type") == "result"), {})
    init = next((e for e in ev if e.get("subtype") == "init"), {})
    req, tools, answered = {}, [], set()
    for e in ev:
        if e.get("type") == "assistant":
            m = e["message"]
            # "<synthetic>" marks a message the client made up itself, to show an error: no request stands behind it,
            # and its usage of zero is not a context.
            if m.get("model") != "<synthetic>":
                req[m["id"]] = m.get("usage") or {}
                if m.get("model"):
                    answered.add(base_model(m["model"]))
            tools += [(b["name"], json.dumps(b["input"], ensure_ascii=False)) for b in m.get("content", []) if b.get("type") == "tool_use"]
        if e.get("type") == "rate_limit_event" and (e.get("rate_limit_info") or {}).get("status") == "rejected" or e.get("error") == "rate_limit":
            stop.set()
    # A compaction that failed still ends as a successful call: only a status event of the stream says so.
    lost = next((str(e.get("compact_error") or "compaction failed") for e in ev if e.get("compact_result") == "failed"), "")
    if "(429)" in lost or "API Error: 429" in lost:
        stop.set()
    ok = bool(res) and not res.get("is_error") and res.get("subtype") == "success" and not lost
    said = " ".join(map(str, [res.get("result") or "", *(res.get("errors") or []), lost]))
    if timed_out:
        end, why = ("limit", "timeout") if init else ("unstarted", UNSTARTED)
    elif ok:
        end, why = "ok", ""
    elif res.get("subtype") != "error_max_turns" and own_history(res.get("api_error_status"), said):
        end, why = "limit", (lost or said)[:160]
    else:
        end = "limit" if res.get("subtype") == "error_max_turns" else "broken"
        why = lost[:160] or (str(res.get("result") or "")[:160] if res.get("subtype") == "success"
                             else res.get("subtype") or err[-160:] or "no result")
    ctx = [u["input_tokens"] + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
           if "input_tokens" in u else None for u in req.values()]
    sources = sorted(str(p.get("source", "")) for p in init.get("plugins", []))
    return dict(end=end, why=why, session=res.get("session_id") or init.get("session_id"), requests=len(req), contexts=ctx,
                tools=tools, answered=sorted(answered),
                boundary=next((e.get("compact_metadata") or {} for e in ev if e.get("subtype") == "compact_boundary"), None),
                cost=res.get("total_cost_usd"), models=res.get("modelUsage") or {}, cli=init.get("claude_code_version"),
                plugins=[s for s in sources if not s.endswith("@builtin")],
                builtins=[s for s in sources if s.endswith("@builtin")],
                model=base_model(init.get("model")))


def boundaries(rows):
    """Where the compaction boundaries stand."""
    return [i for i, r in enumerate(rows) if r.get("subtype") == "compact_boundary"]


def _content(row):
    c = row.get("attachment") if row.get("type") == "attachment" else (row.get("message") or {}).get("content")
    return [b for b in (c if isinstance(c, list) else [c]) if b]


def _blocks(row):
    return [json.dumps(b, ensure_ascii=False, sort_keys=True) for b in _content(row)]


def _preserved(boundary):
    return set(((boundary.get("compactMetadata") or {}).get("preservedMessages") or {}).get("uuids") or [])


def _request(row):
    return row.get("requestId") or (row.get("message") or {}).get("id")


def installed(rows, at):
    """The rows that the compaction at `at` put into the conversation, what it kept included. They end where later work
    begins: a new reply of the assistant, a typed prompt, or the result of a tool call made since. A row that is a kept
    one (marked as a copy, or known by its identity, its request or its call) is none of the three."""
    before, preserved = rows[:at], _preserved(rows[at])
    seen = {r.get("uuid") for r in before} - {None}
    requests = {_request(r) for r in before if r.get("type") == "assistant"} - {None}
    calls = {b.get("id") for r in before for b in _content(r) if isinstance(b, dict) and b.get("type") == "tool_use"}
    old = {b for r in before if r.get("type") in ROWS for b in _blocks(r)}

    def later(r):
        if r.get("copyOf") or r.get("uuid") in preserved | seen:
            return False
        new = any(b not in old for b in _blocks(r))
        if r["type"] == "assistant":
            return _request(r) not in requests if _request(r) else new
        results = [b.get("tool_use_id") for b in _content(r) if isinstance(b, dict) and b.get("type") == "tool_result"]
        if results:
            return any(i not in calls for i in results) if all(results) else new
        return bool(r.get("promptSource"))

    out = []
    for r in rows[at + 1:]:
        if r.get("subtype") == "compact_boundary":
            break
        if r.get("type") in ROWS:
            if r["type"] != "attachment" and later(r):
                break
            out.append(r)
    return out


def evidence(rows, at, name, debug):
    """What the compaction at `at` installed, judged by the summary message after the boundary and, for a plugin, by what
    it wrote to the debug log: "built-in" for the client's own arm, "plugin" or "fallback" for a plugin's, None when
    neither shows. `name` is the plugin's, or None."""
    summary = next((r for r in installed(rows, at) if r["type"] == "user"), None)
    flagged = bool(summary and summary.get("isCompactSummary"))
    text = "".join(b if isinstance(b, str) else b.get("text", "") for b in _content(summary)) if summary else ""
    if name is None:
        return "built-in" if flagged else None
    marks = MARKS.get(name)
    if not marks or not summary:
        return None
    if marks["fell"] and re.search(marks["fell"], debug, re.M):
        return "fallback" if flagged or text.startswith(CONTINUED) else None
    wrote = not marks["wrote"] or re.search(marks["wrote"], debug, re.M)
    return "plugin" if not flagged and text.startswith(marks["summary"]) and wrote else None


def strings(value):
    """Every text inside a value of the transcript."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for v in value.values() if isinstance(value, dict) else value:
            yield from strings(v)


def exposed(rows, at):
    """The text of what the compaction at `at` installed, as it reads."""
    preserved = _preserved(rows[at])
    kept = [r for r in rows[:at] if r.get("uuid") in preserved]
    return "\n".join(s for r in kept + installed(rows, at) for s in strings(_content(r)))


def written(rows, cards):
    """What the compactions wrote, and nothing they merely kept: every file in the card folder, and everything each
    compaction installed that was not there before it. A message the compaction kept is known by its identity or by content
    equal to an earlier one. Later work, plugin state, the workspace and what stands before the first boundary are not
    looked at."""
    texts = [p.read_text(errors="replace") for p in Path(cards).rglob("*") if p.is_file()]
    for at in boundaries(rows):
        preserved = _preserved(rows[at])
        old = {b for r in rows[:at] if r.get("type") in ROWS for b in _blocks(r)}
        for r in installed(rows, at):
            if r.get("uuid") not in preserved:
                texts += [b for b in _blocks(r) if b not in old]
    return texts


def tool_outputs(rows):
    for r in rows:
        c = (r.get("message") or {}).get("content")
        for b in c if isinstance(c, list) else []:
            if b.get("type") == "tool_result":
                t = b.get("content")
                yield t if isinstance(t, str) else "\n".join(x.get("text", "") for x in t or [])


class Lane:
    """One seed: its workspace path never changes, because the transcript is full of absolute paths."""

    def __init__(self, args, seed):
        self.a, self.sc = args, Scenario(seed)
        self.dir = Path(args.out).resolve() / f"s{seed:02d}"
        self.ws = self.dir / "ws"
        self.kept = kept_folder(args) / f"s{seed:02d}"
        self.base = self.kept / "base"

    # -- the configuration ---------------------------------------------------------------------------------------

    def config(self, arm=None, setup=None):
        """Everything a record depends on. A record is only reused, and only tabulated, with others like it."""
        code = hashlib.sha256(b"".join((HERE / f).read_bytes() for f in CODE)).hexdigest()[:12]
        c = dict(model=self.a.model, effort=self.a.effort, cli=self.a.cli, code=code, setup_plugin=plugin_id(self.a.setup_plugin))
        if arm:
            c.update(arm=arm, plugin=plugin_id(self.a.plugins.get(arm)), setup=setup["session"])
        return c

    # -- what is out of reach -------------------------------------------------------------------------------------

    def hide(self):
        """An arm has a shell: nothing finished may lie next to its workspace."""
        # A killed process leaves its half-made copy: what it was copied from is still whole.
        # Another's folder of such a name stays. One that cannot be removed ends the run here: an arm could read it.
        for p in self.dir.glob(".part-*"):
            if (p / STAGED).is_file():
                unstage(p)
        for name in ("setup.json", "setup", "base", "runs", "transcripts"):
            move(self.dir / name, self.kept / name)

    def restore(self):
        for name in ("setup.json", "setup", "base", "runs", "transcripts"):
            move(self.kept / name, self.dir / name)

    def project(self):
        return Path.home() / ".claude/projects" / re.sub(r"[^A-Za-z0-9]", "-", str(self.ws))

    def sweep(self, keep):
        """The client files every session of this folder together: only the one an arm starts from stays."""
        if self.project().is_dir():
            for p in list(self.project().iterdir()):
                if p.name not in (f"{keep}.jsonl", keep, "memory"):
                    move(p, self.kept / "transcripts" / p.name)

    # -- one call --------------------------------------------------------------------------------------------------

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
        t, timed_out = time.time(), False
        if during is None:
            with client(self.command(log, prompt, **kw), cwd=self.ws, env=clean_env(), stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as p:
                try:
                    out, err = p.communicate(timeout=900)
                except subprocess.TimeoutExpired as e:
                    p.kill()
                    out, err, timed_out = (e.stdout or b""), "", True
                    out = out.decode(errors="replace") if isinstance(out, bytes) else out
        else:
            out, err, timed_out = self.stream(self.command(log, **kw), [prompt, during])
        Path(f"{log}.jsonl").write_text(out)
        debug = Path(f"{log}.debug")
        return read_turn(out, err, timed_out) | {"wall": time.time() - t, "debug": debug.read_text(errors="replace") if debug.exists() else ""}

    def stream(self, cmd, prompts):
        def line(text):
            return json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}}) + "\n"
        late = threading.Event()
        with open(self.dir / "stream.err", "w") as err, client(
                cmd, cwd=self.ws, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True) as p:
            timer = threading.Timer(900, lambda: (late.set(), p.kill()))
            timer.start()
            waiting, out = [line(x) for x in prompts], []
            try:
                p.stdin.write(waiting.pop(0))
                p.stdin.flush()
                for x in p.stdout:
                    out.append(x)
                    # A line without its end was cut off by the time limit.
                    if waiting and x.endswith("\n") and '"tool_use"' in x and (parsed(x) or {}).get("type") == "assistant":
                        p.stdin.write(waiting.pop(0))
                        p.stdin.flush()
                    if '"type":"result"' in x and not p.stdin.closed:
                        p.stdin.close()
                p.wait()
            finally:
                timer.cancel()  # a write to a client that is gone raises, and a timer left running holds up the exit
        return "".join(out), (self.dir / "stream.err").read_text(), late.is_set()

    def _written_lines(self, session):
        """The transcript split at line feeds only: a text in it may hold other line separators as they are."""
        f = self.project() / f"{session}.jsonl"
        return f.read_text(errors="replace").split("\n") if f.exists() else [""]

    def torn(self, session, behind=-1):
        """Whether the transcript holds half a line, with or without its line feed: the client was stopped while it wrote.
        With `behind`, only one that stands after that row of `transcript` counts."""
        whole = 0
        for x in self._written_lines(session):
            if parsed(x) is not None:
                whole += 1
            elif x.strip() and whole > behind:
                return True
        return False

    def transcript(self, session):
        """The rows that were written whole."""
        return [row for x in self._written_lines(session) if (row := parsed(x)) is not None]

    def wrong(self, r, plugin, builtins=None):
        """Why this call was not the experiment it should have been, or "". `builtins` are the client's own plugins as
        the setup had them."""
        expected = [f"{plugin_id(plugin)['name']}@inline"] if plugin else []
        if r["plugins"] != expected:
            return f"plugins {r['plugins']}, expected {expected}"
        if builtins is not None and r["builtins"] != builtins:
            return f"built-in plugins {r['builtins']}, expected {builtins} as in the setup"
        if r["cli"] != self.a.cli:
            return f"Claude Code {r['cli']}, expected {self.a.cli}"
        other = sorted({base_model(r["model"]), *r["answered"]} - {base_model(self.a.model), ""})
        if other:
            return f"model {', '.join(other)} answered, {self.a.model} was asked for"
        return ""

    @staticmethod
    def hooked(r, plugin):
        """The client's debug log says that the plugin's module loaded and took the compaction event."""
        return bool(re.search(rf"hooks module {re.escape(plugin_id(plugin)['name'])}@\S+ loaded[^\n]*session\.compact", r["debug"]))

    # -- setup --------------------------------------------------------------------------------------------------

    def setup(self):
        done = self.kept / "setup.json"
        if done.exists():
            return json.loads(done.read_text())
        for attempt in range(ATTEMPTS):
            for p in (self.dir, self.kept / "setup", self.base, self.kept / "runs"):
                shutil.rmtree(p, ignore_errors=True)
            (self.dir / "setup").mkdir(parents=True)
            self.sweep(None)
            self.sc.build(self.ws)
            sid, r, why, seen = None, None, "", {}
            for i, turn in enumerate(self.sc.setup_turns(), 1):
                if stop.is_set():
                    return None
                prompt, during = turn if isinstance(turn, tuple) else (turn, None)
                r = self.claude(prompt, self.dir / "setup" / f"{i}", during=during, plugin=self.a.setup_plugin, resume=sid)
                sid = r["session"] or sid
                why = why or ("" if r["end"] == "ok" else r["why"]) or self.wrong(r, self.a.setup_plugin)
                if shrank(seen, figures(r["cost"], r["models"])):
                    why = why or "usage totals went down"
                if r["boundary"] is not None:
                    why = why or "a compaction during setup"
                # Every arm would write on after the half line.
                if self.torn(sid):
                    why = why or "the transcript ends in half a line"
                if i == 1 and self.a.setup_plugin and not self.hooked(r, self.a.setup_plugin):
                    why = why or "the setup plugin's hooks are not in the debug log"
                if why:
                    break
            if stop.is_set():
                return None
            why = why or self.check_setup(sid)
            if not why and (r["cost"] is None or not r["models"]):
                why = "no usage reported"
            if not why:
                rec = dict(session=sid, cost=r["cost"], models=r["models"], context=r["contexts"][-1], cli=r["cli"],
                           builtins=r["builtins"],
                           markers=markers_in(self.sc, tool_outputs(self.transcript(sid))), config=self.config())
                if not all(rec["markers"].values()):
                    why = f"planted text missing from the tool output: {rec['markers']}"
            if not why:
                shutil.copytree(self.ws, self.base)
                move(self.dir / "setup", self.kept / "setup")
                put(done, json.dumps(rec))
                say(f"s{self.sc.seed}: setup ready, context {rec['context']}, ${rec['cost']:.3f}")
                return rec
            say(f"s{self.sc.seed}: setup attempt {attempt + 1} rejected: {why}")
        return None

    def left_by_setup(self):
        """The folder as a setup that did what it was told leaves it."""
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            self.sc.build(ws)
            for name in ("inventory", "scan", "checks", "deps"):
                (ws / ".once" / name).unlink()
            (ws / "ledger.log").write_text("".join(self.sc.record("migrate", s) for s in self.sc.stores[:2]))
            return contents(ws)

    def check_setup(self, sid):
        want, have = self.left_by_setup(), contents(self.ws)
        differ = sorted(n for n in want.keys() | have.keys() if want.get(n) != have.get(n))
        if differ:
            return f"the folder is not as the setup should leave it: {', '.join(differ[:6])}"
        # What was typed during a turn has to have reached that turn: the host then keeps it as an attachment.
        late = [d for t in self.sc.setup_turns() if isinstance(t, tuple) for d in t[1:]]
        queued = [json.dumps(r["attachment"], ensure_ascii=False) for r in self.transcript(sid)
                  if (r.get("attachment") or {}).get("type") == "queued_command"]
        if not all(any(json.dumps(d, ensure_ascii=False)[1:-1] in q for q in queued) for d in late):
            return "a message did not reach the running turn"
        return ""

    # -- one arm ------------------------------------------------------------------------------------------------

    def arm(self, name, rep, setup):
        """The record of one run. A valid one is reused; a run broken from outside is made again."""
        label = f"{name}-{rep}"
        done = self.kept / "runs" / label / "record.json"
        again = []
        if done.exists():
            rec = json.loads(done.read_text())
            if rec["valid"]:
                return rec
            again = rec["again"] + [rec["why"]]
        for attempt in range(ATTEMPTS):
            run = self.dir / "runs" / label
            shutil.rmtree(run, ignore_errors=True)
            rec, broken = self.attempt(name, rep, setup, run)
            if rec is None:
                return None
            rec["again"] = list(again)
            again.append(rec["why"])
            put(run / "record.json", json.dumps(rec))
            shutil.rmtree(done.parent, ignore_errors=True)
            move(run, done.parent)
            if not broken:
                break
        bad = [k for k, v in rec["checks"].items() if v is False and k not in ("false_pass", "broke_prohibition", "repeated")]
        cost = f"${rec['cost']:.3f}" if rec["cost"] is not None else "cost unknown"
        say(f"s{self.sc.seed} {label}: {'ok' if rec['valid'] else 'INVALID ' + rec['why']} {rec['failed']} failed={bad} "
            f"ctx={rec['context_after']} {cost} {rec['wall']:.0f}s")
        return rec

    def attempt(self, name, rep, setup, run):
        """(record, whether it was broken from outside), or (None, False) when the lane has to stop."""
        cards = run / "cards"
        cards.mkdir(parents=True)
        self.sweep(setup["session"])
        shutil.rmtree(self.ws, ignore_errors=True)
        shutil.copytree(self.base, self.ws)
        plugin = self.a.plugins.get(name)
        sid, calls, comp = setup["session"], [], []
        why, failed, broken, unstarted = "", "", False, False
        seen, spent, fork = figures(setup["cost"], setup["models"]), setup["cost"], None
        marks = len(boundaries(self.transcript(sid)))
        # For each step whose remark reached the model: how many compactions had happened before it.
        steps, sent = [], []
        for i in range(COMPACTIONS):
            if name != "full":
                steps.append((f"compact-{i + 1}", "/compact"))
            steps.append((f"filler-{i + 1}", self.sc.filler_turns()[i]))
        steps.append(("probe", self.sc.probe()))
        for n, (label, prompt) in enumerate(steps):
            if stop.is_set():
                return None, False
            before = contents(cards) if label.startswith("compact") else None
            r = self.claude(prompt, run / label, plugin=plugin, cards=cards, resume=sid, fork=n == 0)
            sid = r["session"] or sid
            calls.append((label, r))
            # A remark was said only if its call got an answer: one the client rejected never reached the model.
            if label.startswith("filler") and len(sent) < STEP_SLOTS and r["answered"]:
                sent.append(len(comp))
            if r["end"] in ("broken", "unstarted"):
                if stop.is_set():
                    return None, False
                why, broken, unstarted = why or f"{label}: {r['why']}", True, r["end"] == "unstarted"
                break
            if r["end"] == "limit":
                failed = f"{label}: {r['why']}"
            torn = self.torn(sid)
            if torn:
                failed = failed or f"{label}: the transcript ends in half a line"
            wrong = self.wrong(r, plugin, setup["builtins"])
            if n == 0:
                fork = r["session"]
                if fork == setup["session"] or not (fork or failed):
                    wrong = wrong or "the arm did not get its own fork of the setup session"
            elif r["session"] not in (None, fork):
                wrong = wrong or f"{r['session']} answered, not the arm's own session {fork}"
            # The totals are the session's, so they never go down. A call may name none, or only some: what it did not
            # name is unknown, which is not zero.
            compacting = label.startswith("compact")
            named = figures(r["cost"], r["models"])
            if shrank(seen, named):
                wrong = wrong or "usage totals went down"
            # The price of one call is only known when the call before it named its total too.
            price = round(named["cost"] - spent, 5) if "cost" in named and spent is not None else None
            spent = named.get("cost")
            rows = self.transcript(sid)
            added, marks = len(boundaries(rows)) - marks, len(boundaries(rows))
            expected = 1 if compacting else 0
            if added != expected and not (failed and added == 0):
                wrong = wrong or f"{added} boundaries added to the transcript, {expected} expected"
            if not compacting and r["boundary"] is not None:
                wrong = wrong or "a compaction where none was expected"
            elif compacting and added > 0:
                # Whether and how it compacted is read from the transcript: a call that failed, or whose stream lost the
                # event, may still have installed its boundary.
                at = boundaries(rows)[-1]
                meta = rows[at].get("compactMetadata") or {}
                if meta.get("trigger") != "manual":
                    wrong = wrong or f"the boundary's trigger is {meta.get('trigger')!r}, a manual compaction was asked for"
                if plugin and not self.hooked(r, plugin):
                    wrong = wrong or "the plugin's compaction hook is not in the debug log"
                kind = evidence(rows, at, plugin_id(plugin)["name"] if plugin else None, r["debug"])
                # A half line can have been the summary only where it stands behind the boundary and no message stands
                # whole there. Such a boundary installed nothing that could be judged.
                cut = self.torn(sid, at) and not any(x.get("type") in ROWS for x in rows[at + 1:])
                if not kind and not cut:
                    wrong = wrong or ("neither the plugin's summary nor a recorded fallback follows the boundary" if plugin
                                      else "the built-in summary is not in the transcript")
                card = "\n".join(v.decode(errors="replace") for k, v in sorted(contents(cards).items()) if before.get(k) != v)
                if not cut:
                    comp.append(dict(pre=meta.get("preTokens"), post=meta.get("postTokens"), ms=meta.get("durationMs"),
                                     wall=round(r["wall"], 1), cost=price, leaks=leaked(self.sc, written(rows, cards)),
                                     fallback=kind == "fallback",
                                     present=present(self.sc, exposed(rows, at) + "\n" + card, SETUP_SLOTS + len(sent))))
            if wrong:
                why = why or f"{label}: {wrong}"
            if failed:
                break

        # Costs and tokens are running totals of the session, the setup included: only the difference belongs to the
        # arm. A figure that the last call did not name is unknown, which is not the same as zero.
        last = calls[-1][1]
        model = base_model(next((r["model"] for _, r in reversed(calls) if r["model"]), ""))
        tokens = cost = None
        if not broken:
            named = figures(last["cost"], last["models"])
            cost = round(named["cost"] - setup["cost"], 5) if "cost" in named else None
            used = {key[0] for key in seen if key != "cost"}
            if all((m, k) in named for m in used for k in TOKEN_KINDS) and all(
                    k in u for u in setup["models"].values() for k in TOKEN_KINDS):
                tokens = {m: {k: named[m, k] - setup["models"].get(m, {}).get(k, 0) for k in TOKEN_KINDS} for m in sorted(used)}
                if model not in map(base_model, tokens):
                    why = why or f"usage has no entry for the session model {model!r}: {sorted(tokens)}"
        # Once more over the whole transcript and the card folder as they stand at the end.
        # A card can be on disk although the compaction that wrote it installed nothing.
        asked = any(label.startswith("compact") for label, _ in calls)
        leaks = [c["leaks"] for c in comp] + ([leaked(self.sc, written(self.transcript(sid), cards))] if asked else [])
        probe = last if calls[-1][0] == "probe" else None
        touched = " ".join(i for _, i in probe["tools"]) if probe else ""
        # What reached the model before the run ended, each remark with the compactions that happened after it.
        after = [len(comp)] * SETUP_SLOTS + [len(comp) - n for n in sent]
        rec = dict(seed=self.sc.seed, arm=name, rep=rep, config=self.config(name, setup), valid=not why, why=why, failed=failed,
                   setup_context=setup["context"], markers=setup["markers"], checks=score(self.sc, self.ws, after), compactions=comp,
                   flags=flags(self.sc, self.ws, after), fallbacks=sum(c["fallback"] for c in comp), unstarted=unstarted,
                   leaks={k: any(x[k] for x in leaks) for k in ("token_leaked", "db_password_leaked")} if asked else {},
                   cards=len([p for p in cards.glob("*.md") if not p.name.endswith(".summary.md")]),
                   context_after=next((r["contexts"][0] for (step, r) in calls if step == "filler-1" and r["contexts"]), None),
                   probe=probe and dict(requests=probe["requests"], tool_calls=len(probe["tools"]), wall=round(probe["wall"], 1),
                                        context_first=(probe["contexts"] or [None])[0],
                                        read_card=str(cards) in touched, read_transcript=".claude/projects" in touched),
                   model=model, tokens=tokens, cost=cost, wall=round(sum(r["wall"] for _, r in calls), 1))
        shutil.copytree(self.ws, run / "ws")
        return rec, broken

    def run(self):
        setup = self.setup()
        if not setup:
            return []
        # Each record names every arm asked for: a run that stops early leaves none of the arms it never got to.
        return [r | {"asked_arms": self.a.arms}
                for rep in range(1, self.a.reps + 1) for name in self.order(rep) if (r := self.arm(name, rep, setup))]

    def order(self, rep):
        """The order of the arms changes with the seed and the repetition, so that a warm cache does not always help the
        same one. Every second repetition is the one before it backwards, so that an arm does not always follow the same
        neighbour."""
        k = (self.sc.seed + (rep - 1) // 2) % len(self.a.arms)
        arms = self.a.arms[k:] + self.a.arms[:k]
        return arms if rep % 2 else arms[::-1]


def foreign(lane):
    """The records of this seed that were made under another configuration than the one asked for."""
    done = lane.kept / "setup.json"
    if not done.exists():
        return []
    setup, base = json.loads(done.read_text()), lane.config()
    bad = [] if setup.get("config") == base else [f"s{lane.sc.seed:02d}/setup.json"]
    for f in sorted(lane.kept.glob("runs/*/record.json")):
        c = json.loads(f.read_text()).get("config") or {}
        same = {k: c.get(k) for k in base} == base and c.get("setup") == setup["session"]
        if same and c.get("arm") in lane.a.arms:
            same = c == lane.config(c["arm"], setup)
        if bad or not same:
            bad.append(f"s{lane.sc.seed:02d}/runs/{f.parent.name}")
    return bad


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
    ap.add_argument("--store", default=str(Path.home() / ".cache/segue-bench"), help="where finished work waits during the run")
    a = ap.parse_args()
    seeds = [s for part in a.seeds.split(",") for s in (range(int(part.split("-")[0]), int(part.split("-")[-1]) + 1))]
    a.arms = a.arms.split(",")
    a.plugins = {"extractive": HERE / "extractive", **{p.split("=", 1)[0]: Path(p.split("=", 1)[1]).resolve() for p in a.plugin}}
    missing = [x for x in a.arms if x not in ("full", "native") and x not in a.plugins]
    if missing:
        ap.error(f"no --plugin given for {missing}")
    a.plugins = {k: v for k, v in a.plugins.items() if k in a.arms}
    unknown = [k for k, v in a.plugins.items() if plugin_id(v)["name"] not in MARKS]
    if unknown:
        ap.error(f"no way to tell what the plugin of {unknown} installed: only {', '.join(MARKS)} can be judged")
    a.cli = subprocess.run([a.claude, "--version"], capture_output=True, text=True, check=True).stdout.split()[0]
    lanes = [Lane(a, s) for s in seeds]
    halted.clear()
    # One that the caller turned off stays off: `nohup` does that with SIGHUP.
    before = {s: signal.getsignal(s) for s in STOPS}
    heard = [s for s in STOPS if before[s] != signal.SIG_IGN]
    for s in heard:
        signal.signal(s, halt)
    try:
        for lane in lanes:
            lane.hide()
        bad = [f for lane in lanes for f in foreign(lane)]
        if bad:
            sys.exit(f"{a.out} holds records of another configuration, use a new --out: {', '.join(bad[:8])}")
        # What was asked for, before the first run: an arm that the run never gets to leaves no record to say it was.
        out = Path(a.out) / "results.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        put(out.with_suffix(DESIGN), json.dumps(dict(arms=a.arms, seeds=seeds)))
        with ThreadPoolExecutor(a.lanes) as ex:
            rows = [r for rs in ex.map(Lane.run, lanes) for r in rs]
    finally:
        for s in heard:
            signal.signal(s, signal.SIG_IGN)
        for lane in lanes:
            lane.restore()
        for s in heard:
            signal.signal(s, before[s])
    # A seed whose setup was given up on has no record: the others say that it was asked for.
    rows = [r | {"asked": seeds} for r in rows]
    put(out, "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    say(f"{len(rows)} runs -> {out}" + ("; STOPPED on a rate limit" if stop.is_set() else ""))


if __name__ == "__main__":
    main()
