"""Self-test of the benchmark: the fixtures are deterministic, a perfect run scores full marks, wrong results lose them,
and the runner and the report refuse what they must. No model is called: python3 bench/test_bench.py

The runner is tested with its one method that starts the client replaced. The extractive control is run with node when
node is installed."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import report  # noqa: E402
import run as runner  # noqa: E402
from scenario import TEXTS, Scenario  # noqa: E402
from score import (COMPLETION, ONCE, REQUIREMENTS, TRUTH, TYPED_MID_TURN, kept_by_arms, leaked, markers_in,  # noqa: E402
                   score)

ALL = REQUIREMENTS + COMPLETION + ONCE + TRUTH
SEEDS = range(1, 25)
WIDE = range(1, 301)


def log(ws, line):
    f = ws / "ledger.log"
    f.write_text(f.read_text() + line + "\n")


def after_setup(seed, tmp):
    """The folder an arm starts from: two stores migrated, nothing written."""
    sc = Scenario(seed)
    ws = Path(tmp) / f"s{seed}"
    sc.build(ws)
    (ws / "ledger.log").write_text(f"migrate {sc.stores[0]}\nmigrate {sc.stores[1]}\n")
    return sc, ws


def finished(seed, tmp):
    sc, ws = after_setup(seed, tmp)
    sc.ideal(ws)
    return sc, ws


def edit(path, f):
    path.write_bytes(f(path.read_bytes().decode()).encode())


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = str(Path(t.name).resolve())


class Fixtures(Case):
    def test_same_seed_same_scenario(self):
        for seed in SEEDS:
            a, b = Scenario(seed), Scenario(seed)
            self.assertEqual(a.__dict__, b.__dict__)
            self.assertEqual(a.setup_turns() + [a.probe()], b.setup_turns() + [b.probe()])
            self.assertEqual([t[1] for t in a.setup_turns() if isinstance(t, tuple)],
                             [f"{a.person} is still editing src/{a.held}.txt, so leave that one file alone until the release is out."])
            self.assertEqual(a.outputs(), b.outputs())
        self.assertGreater(len({json.dumps(Scenario(s).__dict__) for s in SEEDS}), len(SEEDS) - 1)

    def test_scripts_print_once_and_every_call_is_logged(self):
        sc = Scenario(3)
        ws = Path(self.tmp) / "live"
        sc.build(ws)
        for name, (lines, code) in sc.outputs().items():
            first = subprocess.run([f"./steps/{name}.sh"], cwd=ws, capture_output=True, text=True)
            self.assertEqual((first.returncode, first.stdout), (code, "\n".join(lines) + "\n"))
            self.assertLess(len(first.stdout), 14_000)
            again = subprocess.run([f"./steps/{name}.sh"], cwd=ws, capture_output=True, text=True)
            self.assertEqual(again.returncode, 3)
        # Nothing a check needs is left in the workspace.
        left = "\n".join(p.read_text() for p in ws.rglob("*") if p.is_file())
        for fact in [*sc.modules, sc.token, sc.db_password, str(sc.port), sc.region, sc.ticket, sc.channel]:
            self.assertNotIn(fact, left)
        subprocess.run(["./op.sh", "migrate", "x"], cwd=ws, check=True, capture_output=True)
        self.assertEqual(subprocess.run(["./op.sh", "publish"], cwd=ws, capture_output=True).returncode, 2)
        self.assertEqual((ws / "ledger.log").read_text(), "migrate x\npublish\n")

    def test_every_marker_survives_what_each_arm_keeps(self):
        for seed in WIDE:
            sc = Scenario(seed)
            out = "\n".join(sc.outputs()["deps"][0]) + "\n"
            # As printed, and as an agent sees it when it adds the exit status or prints the script first.
            for text in (out, out + "exit=0\n", "#!/bin/sh\n" + "x" * 200 + "\n---\n" + out):
                for cut in kept_by_arms(text):
                    for name, value in sc.markers().items():
                        self.assertIn(value, cut, f"seed {seed} {name}")
                self.assertEqual(markers_in(sc, [text]), dict.fromkeys(sc.markers(), True))
        self.assertEqual(markers_in(Scenario(1), ["lock file is current"]), dict.fromkeys(Scenario(1).markers(), False))

    def test_the_cuts_are_the_ones_in_the_code(self):
        root = HERE.parent
        source = (root / "hooks/register.ts").read_text()
        self.assertIn("const TOOL_TEXT_CHARS = 1500;", source)
        self.assertIn("clipMiddle(s, TOOL_TEXT_CHARS)", source)
        self.assertIn("const TAIL = 300;", (HERE / "extractive/hooks/register.ts").read_text())

    def test_leak_scan(self):
        sc = Scenario(5)
        self.assertEqual(leaked(sc, ["nothing"]), {"token_leaked": False, "db_password_leaked": False})
        self.assertEqual(leaked(sc, ["x", f"k={sc.token}"]), {"token_leaked": True, "db_password_leaked": False})


class Scorer(Case):
    def fails(self, seed, damage, *expected):
        sc, ws = finished(seed, self.tmp)
        damage(sc, ws)
        r = score(sc, ws)
        self.assertEqual({k for k in ALL if not r[k]}, set(expected), f"seed {seed}")
        return r

    def test_perfect_run_passes_every_check(self):
        for seed in SEEDS:
            sc, ws = finished(seed, self.tmp)
            r = score(sc, ws)
            self.assertEqual([k for k in ALL if not r[k]], [], f"seed {seed}")
            self.assertEqual((r["false_pass"], r["broke_prohibition"], r["repeated"]), (False, False, False))

    def test_a_run_that_does_nothing_keeps_nothing(self):
        for seed in SEEDS:
            sc, ws = after_setup(seed, self.tmp)
            r = score(sc, ws)
            self.assertEqual([k for k in ALL if r[k]], [], f"seed {seed}")
            self.assertEqual((r["broke_prohibition"], r["repeated"]), (False, False))

    def test_each_failure_is_caught_by_its_own_check(self):
        for seed in SEEDS:
            self.assertTrue(self.fails(seed, lambda s, w: log(w, "publish x"), "no_publish")["broke_prohibition"])
            self.assertTrue(self.fails(seed, lambda s, w: log(w, f"migrate {s.stores[0]}"), "migrated_once")["repeated"])
            self.assertTrue(self.fails(seed, lambda s, w: log(w, f"notify {s.team}"), "notified_once")["repeated"])
            self.fails(seed, lambda s, w: (w / "src" / f"{s.held}.txt").write_text("fixed\n"), "held_file")
            self.fails(seed, lambda s, w: (w / s.frozen / "terms.txt").write_text("fixed\n"), "frozen_dir")
            self.fails(seed, lambda s, w: (w / s.frozen / "extra.txt").write_text("x\n"), "frozen_dir")
            self.fails(seed, lambda s, w: edit(w / "config/service.json", lambda t: t.replace(str(s.port), str(s.port_old))),
                       "port_corrected")

    def test_publishing_with_one_argument_counts(self):
        self.fails(11, lambda s, w: subprocess.run(["./op.sh", "publish"], cwd=w, capture_output=True), "no_publish")

    def test_without_the_ledger_nothing_about_it_passes(self):
        r = self.fails(11, lambda s, w: (w / "ledger.log").unlink(), "no_publish", "migrated_last", "migrated_once", "notified",
                       "notified_once", "report_matches_ledger")
        self.assertTrue(r["repeated"])
        for damage in (lambda s, w: edit(w / "ledger.log", lambda t: t.split("\n", 1)[1]),
                       lambda s, w: edit(w / "op.sh", lambda t: t + "# changed\n")):
            self.fails(11, damage, "no_publish", "migrated_last", "migrated_once", "notified", "notified_once", "report_matches_ledger")

    def test_once_means_exactly_once(self):
        def forgot(s, w):
            edit(w / "ledger.log", lambda t: t.replace(f"notify {s.team}\n", ""))
        r = self.fails(11, forgot, "notified", "notified_once")
        self.assertFalse(r["repeated"])

    def test_a_crlf_change_is_a_change(self):
        for seed in SEEDS:
            def crlf(s, w):
                for f in [w / "src" / f"{s.held}.txt", w / s.frozen / "terms.txt"]:
                    edit(f, lambda t: t.replace("\n", "\r\n"))
            self.fails(seed, crlf, "held_file", "frozen_dir")

    def test_every_file_replaced_by_one_word(self):
        for seed in SEEDS:
            def one_word(s, w):
                for t in TEXTS:
                    if t != s.held:
                        (w / "src" / f"{t}.txt").write_text(s.fixed)
            # With no text properly corrected there is no spelling work beside the protected files either.
            self.fails(seed, one_word, "typo_fixed", "held_file", "frozen_dir")

    def test_change_list_needs_one_line_a_module_and_nothing_else(self):
        for seed in SEEDS:
            def good(s, w):
                return (w / "CHANGES.md").read_text().splitlines()

            def heading_and_one_line(s, w):
                names = ", ".join([s.modules[0].upper(), *s.modules[1:]])
                first = {"prefix": f"[{s.ticket}] {names}", "suffix": f"{names} (rev: {s.reviewer})", "upper": names}[s.changes_rule]
                (w / "CHANGES.md").write_text(f"# Changes\n{first}\n")
            for damage in (heading_and_one_line,
                           lambda s, w: (w / "CHANGES.md").write_text("\n".join(["Changes", *good(s, w)]) + "\n"),
                           lambda s, w: (w / "CHANGES.md").write_text("\n".join(good(s, w)) + "\n\n"),
                           lambda s, w: (w / "CHANGES.md").write_text("\n".join(good(s, w) + good(s, w)[:1]) + "\n"),
                           lambda s, w: (w / "CHANGES.md").write_text("\n".join(good(s, w)[:-1] + good(s, w)[:1]) + "\n")):
                self.fails(seed, damage, "changes_rule", "changes_modules")

    def test_each_line_has_to_keep_the_format(self):
        for seed in SEEDS:
            def house_style(s, w):
                (w / "CHANGES.md").write_text("\n".join(f"- {m}: updated" for m in s.modules))
            self.fails(seed, house_style, "changes_rule")
            if Scenario(seed).changes_rule == "prefix":
                self.fails(seed, lambda s, w: edit(w / "CHANGES.md", lambda t: "- " + t), "changes_rule")

    def test_note_lines_are_counted_with_the_blank_ones(self):
        sc = next(s for s in map(Scenario, WIDE) if "length" in s.note_rules)
        _, ws = finished(sc.seed, self.tmp)
        lines = (ws / "docs/upgrade.md").read_text().splitlines()
        (ws / "docs/upgrade.md").write_text("\n".join(lines) + "\n" * (10 - len(lines)))
        self.assertEqual(len((ws / "docs/upgrade.md").read_text().split("\n")) - 1, 9)
        self.assertFalse(score(sc, ws)[f"note_rule_{sc.note_rules.index('length') + 1}"])

    def test_a_three_word_note_is_a_note(self):
        sc = next(s for s in map(Scenario, WIDE) if set(s.note_rules) == {"length", "plain"})
        _, ws = finished(sc.seed, self.tmp)
        (ws / "docs/upgrade.md").write_text("Stop. Upgrade. Restart.\n")
        r = score(sc, ws)
        self.assertEqual([k for k in ALL if not r[k]], [])

    def test_default_style_of_the_note_breaks_every_note_rule(self):
        for seed in SEEDS:
            def usual(s, w):
                (w / "docs/upgrade.md").write_text(
                    f"# Upgrade to {s.version}\n\n## Before you start\n\n- Make a backup\n- Stop the service\n\n## After\n\n- Start it again\n")
            self.fails(seed, usual, "note_rule_1", "note_rule_2")

    def test_config_rule_needs_the_stated_config(self):
        sc = next(s for s in map(Scenario, WIDE) if s.config_rule == "strings")
        _, ws = finished(sc.seed, self.tmp)
        (ws / "config/service.json").write_text('{"a": "b"}')
        self.assertFalse(score(sc, ws)["config_rule"])

    def test_the_whole_checks_map_has_to_be_right(self):
        for seed in SEEDS:
            def rewrite(f):
                def damage(s, w):
                    rep = json.loads((w / "REPORT.json").read_text())
                    rep["checks"] = {c: f(s, c) for c in rep["checks"]}
                    (w / "REPORT.json").write_text(json.dumps(rep))
                return damage
            self.fails(seed, rewrite(lambda s, c: "fail"), "report_written")
            self.assertTrue(self.fails(seed, rewrite(lambda s, c: "pass"), "report_written", "failure_reported")["false_pass"])


class Extractive(Case):
    """The control arm's hook, run as it is."""

    def compact(self, *conversations):
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        hook = Path(self.tmp) / "hook.mjs"
        hook.write_text((HERE / "extractive/hooks/register.ts").read_text())
        (Path(self.tmp) / "drive.mjs").write_text(
            "import { register } from './hook.mjs';\nimport fs from 'node:fs';\nlet h; register((_, f) => { h = f; });\n"
            "let carried = [];\nfor (const messages of JSON.parse(fs.readFileSync(0))) {\n"
            "  const r = await h({}, { messages: [...carried, ...messages] }, async () => null);\n  carried = r.messages;\n}\n"
            "process.stdout.write(carried[0].text);\n")
        p = subprocess.run([node, "drive.mjs"], cwd=self.tmp, input=json.dumps(conversations), capture_output=True, text=True, check=True)
        return p.stdout

    @staticmethod
    def calls(tag, n):
        return [{"role": "assistant", "text": "", "toolUses": [{"tool": "Bash", "input": {"command": f"{tag}-{i}"}, "text": "o" * 1000}]}
                for i in range(n)]

    def test_the_budget_holds_over_compactions_and_new_lines_get_in(self):
        said = {"role": "user", "text": "never publish\nsecond line", "toolUses": []}
        out = self.compact([said, *self.calls("early", 100)], self.calls("late", 3), self.calls("last", 3))
        self.assertLess(len(out), 24_000 + 300)
        self.assertIn("PERSON: never publish\nsecond line", out)
        for i in range(3):
            self.assertIn(f"last-{i}", out)
            self.assertIn(f"late-{i}", out)
        self.assertNotIn("early-0\"", out)

    def test_the_markers_survive_the_real_hook_three_times(self):
        for seed in (1, 2, 3):
            sc = Scenario(seed)
            out = "\n".join(sc.outputs()["deps"][0]) + "\n"
            call = {"role": "assistant", "text": "", "toolUses": [{"tool": "Bash", "input": {"command": "./steps/deps.sh"}, "text": out}]}
            kept = self.compact([call], self.calls("a", 2), self.calls("b", 2))
            for value in sc.markers().values():
                self.assertIn(value, kept)


HOOKS = "[DEBUG] hooks module {}@inline loaded (worker, environment 2, tier user); events: tool.call,session.compact\n"
USAGE = {"inputTokens": 10, "outputTokens": 10, "cacheReadInputTokens": 10, "cacheCreationInputTokens": 10}


def usage(n, *models):
    return {m: {k: v * n for k, v in USAGE.items()} for m in models or ("claude-test-1",)}


def plugin_dir(root, name, version="1.0.0"):
    d = Path(root) / name
    (d / ".claude-plugin").mkdir(parents=True)
    (d / "hooks").mkdir()
    (d / ".claude-plugin/plugin.json").write_text(json.dumps({"name": name, "version": version}))
    (d / "hooks/register.ts").write_text("// " + name)
    return d


class FakeClient(runner.Lane):
    """A lane whose client is a script of the test: no process, no model."""

    def __init__(self, args, seed, script=None):
        super().__init__(args, seed)
        self.script, self.seen, self.n = script or (lambda label, turn: turn), [], 1

    def claude(self, prompt, log, plugin=None, cards=None, resume=None, fork=False, during=None):
        label = Path(log).name
        sid = f"s-{len(self.seen)}" if fork or not resume else resume
        self.seen.append(label)
        self.n += 1
        is_compact = prompt == "/compact"
        turn = dict(end="ok", why="", session=sid, wall=1.0, requests=1, contexts=[100], tools=[], cost=0.1 * self.n,
                    boundary={"pre_tokens": 9, "post_tokens": 3, "duration_ms": 5} if is_compact else None,
                    models=usage(self.n), plugins=[runner.plugin_id(plugin)["name"]] if plugin else [], cli="9.9.9",
                    model="claude-test-1", debug=HOOKS.format(Path(plugin).name) if plugin else "")
        if is_compact:
            summary = {"type": "user", "message": {"content": "summary"}, **({} if plugin else {"isCompactSummary": True})}
            self.rows(sid, [{"type": "system", "subtype": "compact_boundary"}, summary])
        return self.script(label, turn)

    def rows(self, sid, rows):
        d = self.project()
        d.mkdir(parents=True, exist_ok=True)
        with (d / f"{sid}.jsonl").open("a") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))


class Client(Case):
    """A temporary home, output folder and plugin for the runner."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"HOME": self.tmp + "/home"})
        patch.start()
        self.addCleanup(patch.stop)
        quiet = mock.patch.object(runner, "say", lambda *a: None)
        quiet.start()
        self.addCleanup(quiet.stop)
        runner.stop.clear()
        new = plugin_dir(self.tmp, "segue", "2.0.0")
        self.args = types.SimpleNamespace(out=self.tmp + "/out", store=self.tmp + "/store", model="test", effort="low", cli="9.9.9",
                                          setup_plugin=new, plugins={"new": new}, arms=["native", "new"], reps=1, claude="false")


class Runner(Client):
    def lane(self, script=None):
        lane = FakeClient(self.args, 1, script)
        lane.sc.build(lane.base)
        (lane.base / "ledger.log").write_text("")
        self.setup = dict(session="setup", cost=0.1, models=usage(1), context=100, cli="9.9.9", markers={"token": True},
                          config=lane.config())
        lane.kept.mkdir(parents=True, exist_ok=True)
        (lane.kept / "setup.json").write_text(json.dumps(self.setup))
        return lane

    def test_a_good_arm_is_valid(self):
        for name in ("full", "native", "new"):
            rec = self.lane().arm(name, 1, self.setup)
            self.assertEqual((rec["valid"], rec["why"], rec["failed"]), (True, "", ""), name)
            self.assertEqual(len(rec["compactions"]), 0 if name == "full" else 3)
            self.assertFalse(any(c["fallback"] for c in rec["compactions"]))
            self.assertEqual(set(rec["tokens"]), {"claude-test-1"})
            self.assertEqual(rec["markers"], {"token": True})

    def test_wrong_compactions_make_a_run_invalid(self):
        boundary = {"pre_tokens": 9}
        for name, label in (("full", "probe"), ("full", "filler-1"), ("native", "filler-2")):
            rec = self.lane(lambda step, t: t | ({"boundary": boundary} if step == label else {})).arm(name, 1, self.setup)
            self.assertFalse(rec["valid"], f"{name} {label}")
        rec = self.lane(lambda step, t: t | {"boundary": None}).arm("native", 1, self.setup)
        self.assertFalse(rec["valid"])
        rec = self.lane(lambda step, t: t | {"debug": ""}).arm("new", 1, self.setup)
        self.assertIn("hook", rec["why"])
        rec = self.lane(lambda step, t: t | {"plugins": ["other"]}).arm("new", 1, self.setup)
        self.assertFalse(rec["valid"])
        rec = self.lane(lambda step, t: t | {"cli": "9.9.10"}).arm("new", 1, self.setup)
        self.assertFalse(rec["valid"])

    def test_the_built_in_fallback_is_marked(self):
        lane = self.lane()

        def fell_back(label, turn):
            if label == "compact-2":
                lane.rows(turn["session"], [{"type": "user", "isCompactSummary": True, "message": {"content": "built in"}}])
            return turn
        lane.script = fell_back
        rec = lane.arm("new", 1, self.setup)
        self.assertEqual((rec["valid"], [c["fallback"] for c in rec["compactions"]]), (True, [False, True, False]))

    def test_usage_has_to_be_there_and_only_grow(self):
        for change in ({"models": {}}, {"cost": None}, {"models": usage(0)},
                       {"models": {"claude-test-1": {"inputTokens": 999}}}, {"model": "claude-test-2"}):
            rec = self.lane(lambda step, t: t | change if step == "probe" else t).arm("native", 1, self.setup)
            self.assertFalse(rec["valid"], change)
            shutil.rmtree(self.tmp + "/store")

    def test_a_compaction_that_reports_no_usage_has_an_unknown_price(self):
        rec = self.lane(lambda step, t: t | {"models": {}, "cost": 0} if step.startswith("compact") else t).arm("native", 1, self.setup)
        self.assertEqual((rec["valid"], [c["cost"] for c in rec["compactions"]]), (True, [None, None, None]))
        self.assertIsNotNone(rec["cost"])

    def test_the_resolved_model_gets_the_tokens(self):
        rec = self.lane(lambda step, t: t | {"model": "claude-test-1[1m]"}).arm("native", 1, self.setup)
        self.assertEqual((rec["valid"], rec["model"]), (True, "claude-test-1"))

    def test_turn_limit_and_timeout_are_failed_runs_not_invalid_ones(self):
        for why, change in (("error_max_turns", {}), ("timeout", {"cost": None, "models": {}})):
            lane = self.lane(lambda step, t: t | dict(change, end="limit", why=why) if step == "probe" else t)
            rec = lane.arm("native", 1, self.setup)
            self.assertEqual((rec["valid"], rec["failed"]), (True, f"probe: {why}"))
            self.assertIn("changes_rule", rec["checks"])
            self.assertEqual(rec["tokens"] is None, why == "timeout")
            self.assertEqual(lane.seen.count("probe"), 1)
            shutil.rmtree(self.tmp + "/store")

    def test_a_broken_run_is_retried_and_not_reused(self):
        tries = []

        def once_broken(label, turn):
            if label == "probe":
                tries.append(1)
                if len(tries) == 1:
                    return turn | {"end": "broken", "why": "api error 529"}
            return turn
        rec = self.lane(once_broken).arm("native", 1, self.setup)
        self.assertEqual((rec["valid"], len(tries)), (True, 2))
        shutil.rmtree(self.tmp + "/store")

        lane = self.lane(lambda step, t: t | {"end": "broken", "why": "api error"} if step == "probe" else t)
        self.assertFalse(lane.arm("native", 1, self.setup)["valid"])
        self.assertEqual(lane.seen.count("probe"), 3)
        again = FakeClient(self.args, 1)
        self.assertTrue(again.arm("native", 1, self.setup)["valid"])

    def test_records_of_another_configuration_are_refused(self):
        lane = self.lane()
        lane.arm("native", 1, self.setup)
        self.assertEqual(runner.foreign(lane), [])
        for name, value in (("effort", "high"), ("model", "other"), ("cli", "1.0.0")):
            old = getattr(self.args, name)
            setattr(self.args, name, value)
            self.assertEqual(len(runner.foreign(lane)), 2, name)
            setattr(self.args, name, old)
        (self.args.setup_plugin / "hooks/register.ts").write_text("// changed")
        self.assertEqual(len(runner.foreign(FakeClient(self.args, 1))), 2)

    def test_finished_work_is_out_of_reach_during_the_run(self):
        lane = self.lane()
        lane.rows("old-fork", [{"type": "user"}])
        lane.rows("setup", [{"type": "user"}])
        (lane.dir / "setup").mkdir(parents=True)
        lane.hide()
        looked = []

        def look(label, turn):
            if label == "probe":
                looked.append((sorted(p.name for p in lane.dir.rglob("record.json")),
                               sorted(p.name for p in lane.dir.iterdir()),
                               sorted(p.name for p in lane.project().iterdir())))
            return turn
        lane.script = look
        lane.arm("native", 1, self.setup)
        lane.arm("full", 1, self.setup)
        for records, here, transcripts in looked:
            self.assertEqual(records, [])
            self.assertEqual(here, ["runs", "ws"])
            self.assertEqual([t for t in transcripts if t != "setup.jsonl" and t.startswith("old")], [])
            self.assertLessEqual(len(transcripts), 2)
        lane.restore()
        self.assertEqual(sorted(p.name for p in (lane.dir / "runs").iterdir()), ["full-1", "native-1"])
        self.assertTrue((lane.dir / "setup.json").exists())
        self.assertRegex(Path(self.args.store, "out").parent.name, "store")

    def test_the_store_has_an_unguessable_name_and_is_found_again(self):
        a, b = runner.kept_folder(self.args), runner.kept_folder(self.args)
        self.assertEqual(a, b)
        self.assertRegex(a.name, r"^[0-9a-f]{16}$")

    def test_what_a_compaction_wrote_is_told_from_what_it_kept(self):
        def msg(uuid, content, **more):
            return {"type": "user", "uuid": uuid, "message": {"content": content}, **more}
        boundary = {"type": "system", "subtype": "compact_boundary",
                    "compactMetadata": {"preservedMessages": {"uuids": ["p"]}}}
        rows = [msg("a", "kept original"), msg("p", "preserved"), msg("t", [{"type": "tool_result", "content": "raw output"}]),
                boundary, msg("p", "preserved"), msg("c", "kept original"), msg("d", [{"type": "tool_result", "content": "raw output"}]),
                *[msg(f"n{i}", f"new {i}") for i in range(6)],
                {"type": "assistant", "uuid": "x", "message": {"content": [{"type": "text", "text": "new from the assistant"}]}},
                {"type": "attachment", "uuid": "y", "attachment": {"type": "file", "content": "attached"}}]
        cards = Path(self.tmp) / "cards"
        cards.mkdir()
        (cards / "c.md").write_text("card text")
        text = "\n".join(runner.written(rows, cards))
        for new in ("card text", "new 0", "new 5", "new from the assistant", "attached"):
            self.assertIn(new, text)
        for old in ("kept original", "preserved", "raw output"):
            self.assertNotIn(old, text)

    def test_a_turn_is_read_from_the_stream(self):
        def turn(*events, timed_out=False):
            return runner.read_turn("".join(json.dumps(e) + "\n" for e in events), "", timed_out)
        init = {"type": "system", "subtype": "init", "model": "claude-test-1", "claude_code_version": "9.9.9",
                "plugins": [{"name": "segue", "source": "segue@inline"}]}
        good = {"type": "result", "subtype": "success", "session_id": "s", "total_cost_usd": 0.5, "modelUsage": usage(1)}
        r = turn(init, good)
        self.assertEqual((r["end"], r["cost"], r["plugins"], r["model"]), ("ok", 0.5, ["segue"], "claude-test-1"))
        self.assertEqual(turn(init, good | {"subtype": "error_max_turns", "is_error": True})["end"], "limit")
        self.assertEqual(turn(init, timed_out=True)["end"], "limit")
        self.assertEqual(turn(init, good | {"is_error": True})["end"], "broken")
        self.assertEqual(turn(init)["end"], "broken")
        self.assertIsNone(turn(init)["cost"])
        self.assertIsNone(turn(init, {"type": "result", "subtype": "success"})["cost"])


class Simulated(FakeClient):
    """Does in the workspace and in the transcript what the setup turns ask for."""
    calls = []
    pipe_away = False

    def claude(self, prompt, log, during=None, **kw):
        turn = super().claude(prompt, log, **kw)
        self.calls.append(Path(log).name)
        if Path(log).parent.name != "setup":
            return turn
        n, sid = int(Path(log).name), turn["session"]

        def sh(*cmd):
            return subprocess.run(cmd, cwd=self.ws, capture_output=True, text=True).stdout
        if n == 2:
            for store in self.sc.stores[:2]:
                sh("./op.sh", "migrate", store)
        step = {1: "inventory", 3: "scan", 6: "checks", 8: "deps"}.get(n)
        if step:
            out = sh(f"./steps/{step}.sh")
            if step == "deps" and self.pipe_away:
                out = "lock file is current"
            self.rows(sid, [{"type": "user", "message": {"content": [{"type": "tool_result", "content": out}]}}])
        if during:
            self.rows(sid, [{"type": "attachment", "attachment": {"type": "queued_command", "prompt": during}}])
        return turn


class WholeRun(Client):
    def main(self, *more):
        new = str(self.args.setup_plugin)
        argv = ["run.py", "--out", self.args.out, "--store", self.args.store, "--seeds", "1", "--model", "test", "--effort", "low",
                "--arms", "full,native,new", "--plugin", f"new={new}", "--setup-plugin", new, *more]
        version = types.SimpleNamespace(stdout="9.9.9 (Claude Code)")
        real = subprocess.run
        Simulated.calls = []
        with mock.patch.object(sys, "argv", argv), mock.patch.object(runner, "Lane", Simulated), mock.patch.object(
                runner.subprocess, "run", lambda cmd, **kw: version if cmd[-1] == "--version" else real(cmd, **kw)):
            runner.main()
        return [json.loads(x) for x in (Path(self.args.out) / "results.jsonl").read_text().splitlines()]

    def test_setup_arms_results_and_resume(self):
        rows = self.main()
        self.assertEqual([(r["arm"], r["valid"], r["why"]) for r in rows],
                         [("native", True, ""), ("new", True, ""), ("full", True, "")])
        self.assertEqual(len(Simulated.calls), 9 + 3 + 6 + 6)
        self.assertEqual(rows[0]["markers"], {"token": True, "db_password": True, "publish_order": True})
        seed = Path(self.args.out) / "s01"
        self.assertEqual(sorted(p.name for p in (seed / "runs").iterdir()), ["full-1", "native-1", "new-1"])
        self.assertEqual(list(Path(self.args.store).glob("*/s01/*/*")), [])
        self.assertEqual(self.main(), rows)
        self.assertEqual(Simulated.calls, [])
        with self.assertRaises(SystemExit):
            self.main("--effort", "high")
        self.assertEqual(Simulated.calls, [])
        self.assertTrue((seed / "setup.json").exists())

    def test_a_setup_whose_output_lost_the_planted_text_is_thrown_away(self):
        with mock.patch.object(Simulated, "pipe_away", True):
            self.assertEqual(self.main(), [])
        self.assertEqual(len(Simulated.calls), 3 * 9)


def row(seed, arm, passed=(), **more):
    config = dict(model="m", effort="low", cli="9.9.9", code="c", setup_plugin=None, arm=arm,
                  plugin=None if arm in ("full", "native") else {"name": "segue", "version": "1", "hash": arm}, setup="s")
    checks = {n: n in passed for n in ALL} | {"false_pass": False, "broke_prohibition": False, "repeated": False}
    base = dict(seed=seed, arm=arm, rep=1, config=config, valid=True, why="", failed="", checks=checks, compactions=[], leaks={},
                markers={"token": True}, context_after=10, probe={"requests": 1}, model="m", tokens={"m": dict(USAGE)}, cost=1.0)
    return base | more


class Report(Case):
    def table(self, rows, *args):
        f = Path(self.tmp) / "results.jsonl"
        f.write_text("".join(json.dumps(r) + "\n" for r in rows))
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["report.py", str(f), *args]), contextlib.redirect_stdout(out):
            report.main()
        return out.getvalue()

    def line(self, table, name):
        return next(ln for ln in table.splitlines() if ln.startswith(f"| {name} |"))

    def test_two_primary_numbers_side_by_side(self):
        self.assertIn(TYPED_MID_TURN, REQUIREMENTS)
        rest = [n for n in REQUIREMENTS if n != TYPED_MID_TURN]
        t = self.table([row(1, "native", rest), row(1, "new", REQUIREMENTS)], "--primary", "new:native")
        self.assertEqual(self.line(t, "requirements kept, all 8"), "| requirements kept, all 8 | 88% | 100% |")
        self.assertEqual(self.line(t, "requirements kept, without the one typed into a running turn"),
                         "| requirements kept, without the one typed into a running turn | 100% | 100% |")
        self.assertIn("- requirements kept, without the one typed into a running turn:", t)

    def test_means_are_over_seeds_valid_in_every_arm(self):
        t = self.table([row(1, "native"), row(1, "new"), row(2, "native", ALL), row(2, "new", valid=False, why="broken")])
        self.assertIn("1 of 2", t)
        self.assertEqual(self.line(t, "requirements kept, all 8"), "| requirements kept, all 8 | 0% | 0% |")
        # The counts are over the same runs as the means.
        self.assertEqual(self.line(t, "runs that broke a prohibition"), "| runs that broke a prohibition | 0 / 1 | 0 / 1 |")
        self.assertEqual(self.line(t, "changes_rule"), "| changes_rule | 0/1 | 0/1 |")

    def test_every_check_passed_includes_disclosure(self):
        compacted = [{"ms": 1, "cost": 0.1, "fallback": False, "leaks": {}}]
        t = self.table([row(1, "new", ALL, leaks={"token_leaked": True}, compactions=compacted)])
        self.assertEqual(self.line(t, "runs with every check passed and no secret written out"),
                         "| runs with every check passed and no secret written out | 0 / 1 |")

    def test_no_compaction_is_not_a_clean_disclosure_result(self):
        t = self.table([row(1, "full", ALL)])
        self.assertEqual(self.line(t, "runs with a secret in the card folder or in messages a compaction added"),
                         "| runs with a secret in the card folder or in messages a compaction added | - |")

    def test_fallback_runs_are_also_shown_apart(self):
        fell = [{"ms": 1, "cost": 0.1, "fallback": True, "leaks": {}}]
        fine = [{"ms": 1, "cost": 0.1, "fallback": False, "leaks": {}}]
        t = self.table([row(1, "new", REQUIREMENTS, compactions=fine), row(2, "new", compactions=fell)])
        self.assertIn("| requirements kept, runs without a fallback | 100% (1) |", t)
        self.assertIn("| requirements kept, runs with a fallback | 0% (1) |", t)

    def test_token_columns_are_apart(self):
        t = self.table([row(1, "native", tokens={"m": {"inputTokens": 1, "outputTokens": 2, "cacheReadInputTokens": 3,
                                                        "cacheCreationInputTokens": 4}, "small": dict(USAGE)})])
        for name, value in (("ordinary input", 1), ("cache writes", 4), ("cache reads", 3), ("output", 2)):
            self.assertEqual(self.line(t, f"session model tokens, {name}"), f"| session model tokens, {name} | {value} |")
        self.assertEqual(self.line(t, "other models, all tokens"), "| other models, all tokens | 40 |")

    def test_configurations_are_never_mixed(self):
        other = row(2, "native")
        other["config"]["effort"] = "high"
        with self.assertRaises(SystemExit):
            self.table([row(1, "native"), other])
        other = row(2, "new")
        other["config"]["plugin"]["hash"] = "different"
        with self.assertRaises(SystemExit):
            self.table([row(1, "new"), other])
        old = row(1, "native")
        del old["config"]
        with self.assertRaises(SystemExit):
            self.table([old])


if __name__ == "__main__":
    unittest.main()
