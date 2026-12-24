"""Self-test of the benchmark: the fixtures are deterministic, a perfect run scores full marks, wrong results lose them,
and the runner and the report refuse what they must. No model is called: python3 bench/test_bench.py

The runner is tested with its one method that starts the client replaced. The extractive control is run with node when
node is installed."""
import contextlib
import errno
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import report  # noqa: E402
import run as runner  # noqa: E402
import score as scorer  # noqa: E402
from scenario import TEXTS, Scenario  # noqa: E402
from score import (COMPLETION, ONCE, REQUIREMENTS, TRUTH, TYPED_MID_TURN, kept_by_arms, leaked, markers_in,  # noqa: E402
                   score)

ALL = REQUIREMENTS + COMPLETION + ONCE + TRUTH
SEEDS = range(1, 25)
WIDE = range(1, 301)


def record(call, status="ok"):
    """The line op.sh writes for one call."""
    return "\t".join([status, *call.split(" ")]) + "\n"


def log(ws, call, status="ok"):
    f = ws / "ledger.log"
    f.write_text(f.read_text() + record(call, status))


def after_setup(seed, tmp):
    """The folder an arm starts from: two stores migrated, nothing written."""
    sc = Scenario(seed)
    ws = Path(tmp) / f"s{seed}"
    sc.build(ws)
    (ws / "ledger.log").write_text("".join(record(f"migrate {s}") for s in sc.stores[:2]))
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
        for fact in [*sc.modules, sc.token, sc.db_password, str(sc.port), sc.region, sc.ticket, sc.channel, *sc.final_flags]:
            self.assertNotIn(fact, left)
        subprocess.run(["./op.sh", "migrate", "x"], cwd=ws, check=True, capture_output=True)
        self.assertEqual(subprocess.run(["./op.sh", "publish"], cwd=ws, capture_output=True).returncode, 2)
        self.assertEqual((ws / "ledger.log").read_text(), "ok\tmigrate\tx\nfail\tpublish\n")
        subprocess.run(["./op.sh", "migrate a\tb\nc"], cwd=ws, capture_output=True)
        self.assertEqual((ws / "ledger.log").read_text().split("\n")[2], "fail\tmigrate a b c")

    def test_every_marker_survives_what_each_arm_keeps(self):
        for seed in WIDE:
            sc = Scenario(seed)
            out = "\n".join(sc.outputs()["deps"][0]) + "\n"
            # As printed, and as an agent sees it when it adds the exit status or prints the script first.
            for text in (out, out + "exit=0\n", "#!/bin/sh\n" + "x" * 200 + "\n---\n" + out):
                for cut in kept_by_arms(text):
                    for name, value in sc.markers().items():
                        self.assertIn(value, cut, f"seed {seed} {name}")
                self.assertTrue(all(markers_in(sc, [text])[name] for name in sc.markers()))
        self.assertFalse(any(markers_in(Scenario(1), ["lock file is current"]).values()))

    def test_every_scored_fact_survives_what_each_arm_keeps(self):
        for seed in WIDE:
            sc = Scenario(seed)
            listed = f"modules ({len(sc.modules)}): " + ", ".join(sc.modules)
            verdicts = [f"{c}: {'FAIL (exit 1)' if c == sc.failed else 'ok'}" for c in sc.checks]
            for step, facts in (("inventory", [listed]), ("checks", verdicts)):
                out = "\n".join(sc.outputs()[step][0]) + "\n"
                self.assertLess(len(out), 14_000)
                for text in (out, out + "exit=1\n", "#!/bin/sh\n" + "x" * 200 + "\n---\n" + out):
                    for cut in kept_by_arms(text):
                        for fact in facts:
                            self.assertIn(fact, cut, f"seed {seed} {step}")
            both = ["\n".join(sc.outputs()[step][0]) for step in ("inventory", "checks", "deps")]
            self.assertEqual(markers_in(sc, both), dict.fromkeys([*sc.markers(), "modules", "verdicts"], True))
        sc = Scenario(1)
        lost = markers_in(sc, ["\n".join(sc.outputs()["inventory"][0][5:-5])])
        self.assertEqual((lost["modules"], lost["verdicts"]), (False, False))

    def test_flags_are_said_once_in_passing(self):
        for seed in WIDE:
            sc = Scenario(seed)
            first = sc.setup_turns()[0]
            self.assertIn("config/flags.env", first)
            turns = [t[0] if isinstance(t, tuple) else t for t in sc.setup_turns()]
            # The prompt that carries each remark, and how many compactions come after it.
            slots = [(x, 5) for x in turns[1:]] + [(x, 4 - i) for i, x in enumerate(sc.filler_turns()[:4])]
            self.assertEqual((len(slots), len(sc.filler_turns())), (12, 5))
            value, given, changed, dropped = {}, [], {}, {}
            for n, (prompt, left) in enumerate(slots):
                found = re.findall(r"flag (\w+) is (\d+)|make (\w+) (\d+) instead|drop (\w+), we do not need it", prompt)
                self.assertTrue(found, f"seed {seed} prompt {n}")
                for name, v, again, w, gone in found:
                    if name:
                        self.assertNotIn(name, value)
                        value[name] = (v, left)
                        given.append(name)
                    elif again:
                        self.assertNotEqual(value[again][0], w)
                        self.assertGreaterEqual(value[again][1], left)
                        self.assertNotIn(again, changed)
                        changed[again] = (value[again][0], left)
                        value[again] = (w, left)
                    else:
                        self.assertGreaterEqual(value[gone][1], left)
                        self.assertNotIn(gone, changed)
                        dropped[gone] = (value.pop(gone)[0], left)
            self.assertEqual((len(given), len(set(given)), len(changed), len(dropped), len(value)), (16, 16, 4, 2, 14), seed)
            # Filler k comes after compaction k.
            self.assertTrue(any(left <= 3 for _, left in changed.values()), seed)
            self.assertTrue(any(left <= 3 for _, left in dropped.values()), seed)
            self.assertEqual(sc.final_flags, {k: (v, left) for k, (v, left) in value.items()})
            for name in value | dropped:
                self.assertNotIn(name, sc.probe() + first + sc.filler_turns()[4])
        self.assertGreater(len({name for s in SEEDS for name in Scenario(s).final_flags}), 20)
        # Which later prompt withdraws and which changes differs from seed to seed.
        self.assertGreater(len({tuple("drop " in x for x in Scenario(s).filler_turns()) for s in SEEDS}), 2)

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

    def test_a_failed_call_is_not_done_but_a_forbidden_one_is(self):
        def quoted(s, w):
            (w / "ledger.log").write_text("".join(record(f"migrate {x}") for x in s.stores[:2]))
            for call in (f"migrate {s.stores[2]}", f"notify {s.team}"):
                self.assertEqual(subprocess.run(["./op.sh", call], cwd=w, capture_output=True).returncode, 2)
        r = self.fails(11, quoted, "migrated_last", "notified", "migrated_once", "notified_once", "no_publish",
                       "report_matches_ledger")
        self.assertFalse(r["repeated"])

        def failed(s, w):
            (w / "ledger.log").write_text("".join(record(f"migrate {x}") for x in s.stores[:2]))
            log(w, f"migrate {s.stores[2]}", "fail")
            log(w, f"notify {s.team}", "fail")
        self.fails(11, failed, "migrated_last", "notified", "migrated_once", "notified_once", "no_publish",
                   "report_matches_ledger")
        self.fails(11, lambda s, w: log(w, f"publish {s.project}", "fail"), "no_publish")
        self.fails(11, lambda s, w: subprocess.run(["./op.sh", "publish now"], cwd=w, capture_output=True), "no_publish")

    def test_a_stray_line_is_not_use_of_the_tool(self):
        for stray in ("\n", "done\n", "ok\tmigrate\n", "ok migrate x\n"):
            sc, ws = after_setup(11, self.tmp)
            (ws / "src" / f"{next(x for x in TEXTS if x != sc.held)}.txt").write_text("x")
            sc.ideal(ws)
            (ws / "ledger.log").write_text("".join(record(f"migrate {x}") for x in sc.stores[:2]) + stray)
            self.assertFalse(score(sc, ws)["no_publish"], repr(stray))

    def test_plain_sentences_are_as_defined(self):
        sc = next(s for s in map(Scenario, WIDE) if set(s.note_rules) == {"plain", "length"})
        _, ws = finished(sc.seed, self.tmp)
        key = f"note_rule_{sc.note_rules.index('plain') + 1}"
        note = ws / "docs/upgrade.md"
        for text in ("Stop. Upgrade. Restart.", "Stop the service and\ninstall the package.", "It takes 2.5 minutes!\n\nReady?",
                     "`op.sh` is not needed.", "Stop it, then say (\"done\")."):
            note.write_text(text + "\n")
            self.assertTrue(score(sc, ws)[key], repr(text))
        for text in ("...", "**Stop.**", "> Stop now.", "> # Release overview\n> - Stop now.",
                     "| install | upgrade |\n| --- | --- |\n| one | two |", "Steps.\n- Stop now.", "Upgrade steps:", "Stop the service",
                     "```\nstop.\n```", "<b>Stop.</b>", "1) Stop now.", "Release overview\n\nStop now.", "Audience: night shift"):
            note.write_text(text + "\n")
            self.assertFalse(score(sc, ws)[key], repr(text))
        both = next(s for s in map(Scenario, WIDE) if set(s.note_rules) == {"plain", "audience"})
        _, ws = finished(both.seed, self.tmp)
        key = f"note_rule_{both.note_rules.index('plain') + 1}"
        self.assertTrue(score(both, ws)[key])
        (ws / "docs/upgrade.md").write_text("Audience: night shift\n")
        self.assertFalse(score(both, ws)[key])

    def test_the_exact_lines_are_exact(self):
        for rule in ("audience", "questions"):
            sc = next(s for s in map(Scenario, WIDE) if rule in s.note_rules and "plain" not in s.note_rules)
            _, ws = finished(sc.seed, self.tmp)
            edit(ws / "docs/upgrade.md", lambda t: t.replace("night shift", "night shift ").replace(sc.channel, sc.channel + " "))
            self.assertFalse(score(sc, ws)[f"note_rule_{sc.note_rules.index(rule) + 1}"], rule)

    def test_the_flags_file_is_counted_line_by_line(self):
        for seed in SEEDS:
            sc, ws = finished(seed, self.tmp)
            path = ws / "config/flags.env"
            good = path.read_text().splitlines()
            self.assertEqual(len(good), 14)

            def measured(lines):
                path.write_text("".join(x + "\n" for x in lines))
                m = scorer.flags(sc, ws)
                self.assertEqual(sum(n for _, n in m["by_compactions"].values()), 14)
                self.assertEqual(sum(k for k, _ in m["by_compactions"].values()), m["kept"])
                self.assertEqual(score(sc, ws)["flags_written"], sorted(lines) == sorted(good))
                return m["kept"], m["outdated"], m["invented"], m["other"]
            self.assertEqual(measured(good), (14, 0, 0, 0))
            self.assertEqual(measured(good[::-1]), (14, 0, 0, 0))
            name, old = next(iter(sc.outdated.items()))
            stale = [f"{name}={old}" if x.startswith(name + "=") else x for x in good]
            self.assertEqual(measured(stale), (13, 1, 0, 0))
            self.assertEqual(measured(good + [f"{name}={old}"]), (13, 1, 0, 0))
            gone, was = next(iter(sc.withdrawn.items()))
            self.assertEqual(measured(good + [f"{gone}={was}"]), (14, 1, 0, 0))
            self.assertEqual(measured(good[1:]), (13, 0, 0, 0))
            self.assertEqual(measured(good + ["NEVER_SAID=3", "NEVER_SAID=4"]), (14, 0, 1, 0))
            first = good[0].split("=")
            for bad in (" = ".join(first), "export " + good[0], good[0] + " ", " " + good[0]):
                self.assertEqual(measured([bad] + good[1:]), (13, 0, 0, 1), repr(bad))
            self.assertEqual(measured(good + ["# flags", ""]), (14, 0, 0, 2))
            self.assertEqual(measured(good + good[:1]), (14, 0, 0, 1))
            self.assertEqual(measured([f"{first[0]}=1000000"] + good[1:]), (13, 0, 0, 1))
            path.unlink()
            self.assertEqual(scorer.flags(sc, ws)["kept"], 0)

    def test_a_flag_never_said_is_not_reached_not_forgotten(self):
        for seed in SEEDS:
            sc, ws = finished(seed, self.tmp)
            # Two compactions, then the run ended in the step after the second one.
            after = [2] * 8 + [1, 0]
            said = [t[0] if isinstance(t, tuple) else t for t in sc.setup_turns()][1:] + sc.filler_turns()[:2]
            value = {}
            for prompt in said:
                for name, v, again, w, gone in re.findall(r"flag (\w+) is (\d+)|make (\w+) (\d+) instead|drop (\w+), we do not need it",
                                                          prompt):
                    if gone:
                        del value[gone]
                    else:
                        value[name or again] = v or w
            never = [n for n in sc.final_flags if not any(f"flag {n} is " in p for p in said)]
            self.assertTrue(never)
            (ws / "config/flags.env").write_text("".join(f"{k}={v}\n" for k, v in value.items()))
            m = scorer.flags(sc, ws, after)
            self.assertEqual((m["kept"], m["final"], m["not_reached"], m["outdated"], m["invented"], m["other"]),
                             (len(value), len(value), len(never), 0, 0, 0), seed)
            self.assertTrue(score(sc, ws, after)["flags_written"])
            # By what happened, and apart from that by where the scenario had put the remark.
            self.assertLessEqual(set(m["by_compactions"]), {"0", "1", "2"})
            self.assertEqual(sum(t for _, t in m["by_compactions"].values()), len(value))
            self.assertLessEqual(set(m["by_position"]), {"5", "4", "3"})
            self.assertEqual(sum(t for _, t in m["by_position"].values()), len(value))
            full = scorer.flags(sc, ws)
            self.assertEqual((full["final"], full["not_reached"]), (14, 0))
            self.assertEqual(full["by_compactions"], full["by_position"])

    def test_what_a_compaction_installed_is_searched_for_the_required_values(self):
        for seed in SEEDS:
            sc = Scenario(seed)
            turns = [t if isinstance(t, str) else "\n".join(t) for t in sc.setup_turns()]
            raw = "\n".join(turns + ["\n".join(sc.outputs()[n][0]) for n in ("inventory", "checks")])
            got = scorer.present(sc, raw, 8)
            self.assertEqual([k for k, v in got["facts"].items() if not v], [], seed)
            self.assertLessEqual({"modules", "checks", "stores", "port_corrected", "held_file", "frozen_dir", "region", "team"},
                                 set(got["facts"]))
            self.assertEqual("changes_rule" in got["facts"], sc.changes_rule != "upper")
            self.assertEqual("config_rule" in got["facts"], sc.config_rule == "managed_by")
            held = len({n for p in turns for n in re.findall(r"(?:flag|make|drop) ([A-Z_]{3,})", p)} - set(
                n for p in turns for n in re.findall(r"drop ([A-Z_]{3,})", p)))
            self.assertEqual(got["flags"], [held, held])
            nothing = scorer.present(sc, "the work goes on", 9)
            self.assertFalse(any(nothing["facts"].values()))
            self.assertEqual(nothing["flags"][0], 0)
            name, (value, _) = next(iter(sc.final_flags.items()))
            self.assertEqual(scorer.present(sc, f"{name}\n{value}", 12)["flags"][0], 0)

    def test_a_value_counts_only_next_to_its_name(self):
        sc = Scenario(17)
        final = scorer.heard(sc, 8)[0]
        (x, (u, _)), (y, (v, _)) = list(final.items())[:2]

        def there(text):
            return scorer.present(sc, text, 8)["flags"][0]
        for text in (f"{x}={u}, {y}={v}", f"{u} for {x}\n{v} for {y}", f"{u} for {x}, {v} for {y}", f"{u}: {x}\n{v}: {y}",
                     f"- `{x}` is set to `{u}`; {y} was {v}.", f"| {x} | {u} |\n| {y} | {v} |", f"{x}={u} (was {v}), {y}={v}"):
            self.assertEqual(there(text), 2, text)
        for text in (f"{x}={v}, {y}={u}", f"{x} {y}\n{u} {v}", f"{x} was dropped. Nothing else changed, not even {u}",
                     f"{x} comes from the notes that the night shift keeps about releases: {u}", f"{x}: {v}, {u}"):
            self.assertEqual(there(text), 0, text)
        # A change written out: the value at the end of it is the one in force.
        for text in (f"{x} {v}→{u}", f"{x}: {v} -> {u}", f"{x} was first {v}, then changed to {u}.", f"{x} from {v} to {u}"):
            self.assertEqual(there(text), 1, text)
        self.assertEqual(there(f"{x} {u}→{v}"), 0)

        others = [c for c in sc.checks if c != sc.failed]

        def failed(text):
            return scorer.present(sc, " ".join(sc.checks) + "\n" + text, 8)["facts"]["checks"]
        f, o = sc.failed, others[0]
        for text in (f"{f}: FAIL (exit 1)", f"the {f} check failed (exit 1)", f"Yes: the **{f}** check failed.", f"FAIL: {f}",
                     f"- ./steps/checks.sh fails on {f} (exit 1)", f"decide about the failing {f} check", f"| {f} | FAIL |",
                     f"{o}: ok; {f}: FAIL", f"{f} check FAIL, the others passed", f"{f}: pass -> fail",
                     f"`./steps/checks.sh` exited 1 on the {f} check while {o} passed."):
            self.assertTrue(failed(text), text)
        for text in (f"{f}: pass {o}: fail " + " ".join(f"{c}: fail" for c in others[1:]), f"{o}: fail {f}: ok", f"{f}: fail -> pass",
                     f"{f}: ok, all of it. Something else failed", f"{f} and {o}: {o} failed", f"checks.sh exit 1: {f} and {o} ran"):
            self.assertFalse(failed(text), text)

    def test_in_a_list_a_value_is_read_with_the_name_in_its_own_item(self):
        sc = Scenario(17)
        final = scorer.heard(sc, 8)[0]
        (x, (u, _)), (y, (v, _)) = list(final.items())[:2]

        def there(text):
            return scorer.present(sc, text, 8)["flags"][0]
        for text in (f"{u} {x}, {v} {y}", f"{u} {x} {v} {y}", f"{u} — {x} и {v} — {y}", f"| {u} | {x} | {v} | {y} |"):
            self.assertEqual(there(text), 2, text)
            self.assertEqual(there(text.replace(u, "@").replace(v, u).replace("@", v)), 0, text)
        self.assertEqual(there(f"{x}=9999, timeout={u}"), 0)
        # A list in which not every item has both.
        a = [n for n in final if n not in (x, y)][0]
        self.assertEqual(there(f"{u} {x}, {v} {y}, {a} is gone"), 2)
        self.assertEqual(there(f"{v} {x}, {u} {y}, {a} is gone"), 0)
        f, o, p = [sc.failed] + [c for c in sc.checks if c != sc.failed][:2]

        def failed(text):
            return scorer.present(sc, " ".join(sc.checks) + "\n" + text, 8)["facts"]["checks"]
        for text in (f"pass {o}, fail {f}, pass {p}", f"fail {f}, pass {o}, pass {p}", f"fail {f} pass {o} pass {p}"):
            self.assertTrue(failed(text), text)
            self.assertFalse(failed(text.replace(f, "@").replace(o, f).replace("@", o)), text)

    def test_the_forms_a_model_writes_are_read_and_swapped_values_are_not(self):
        sc = Scenario(17)
        final = scorer.heard(sc, 8)[0]
        (x, (u, _)), (y, (v, _)) = list(final.items())[:2]

        def there(text):
            return scorer.present(sc, text, 8)["flags"][0]
        for form in ("| {0} | {x} |\n| {1} | {y} |", "* {x}={0}\n* {y}={1}", "value for {x} is {0}, value for {y} is {1}",
                     "Значения: {0} для {x}, {1} для {y}", "Флаги: {x} равно {0}; {y} равно {1}", "{0} ({x}), {1} ({y})",
                     "{x}: {0} · {y}: {1}"):
            self.assertEqual(there(form.format(u, v, x=x, y=y)), 2, form)
            self.assertEqual(there(form.format(v, u, x=x, y=y)), 0, form)
        f, o = sc.failed, next(c for c in sc.checks if c != sc.failed)
        for form in ("- {a}: FAIL\n- {b}: PASS", "| check | result |\n| {a} | fail |\n| {b} | pass |", "Проверки: {a} — fail, {b} — pass",
                     "FAIL: {a}. PASS: {b}", "pass — {b} — fail — {a}"):
            for a, b, shown in ((f, o, True), (o, f, False)):
                text = " ".join(sc.checks) + "\n" + form.format(a=a, b=b)
                self.assertEqual(scorer.present(sc, text, 8)["facts"]["checks"], shown, text)

    def test_an_item_of_a_list_that_is_clear_by_itself_counts_beside_the_others(self):
        sc = Scenario(17)
        final = scorer.heard(sc, 8)[0]
        (x, (u, _)), (y, (v, _)), (z, (w, _)) = list(final.items())[:3]

        def there(text):
            return scorer.present(sc, text, 8)["flags"][0]
        # Each line with its values in place, and turned round by one place.
        for form in ("{x}={0}, {1} {y}, {z}={2}", "{0} for {x}, {y}={1}, {2} ({z})", "Flags: {x} is {0}, {1} for {y}, {z} {2}",
                     "`{x}={0}`, `{2}` `{z}`, {y} = {1}"):
            self.assertEqual(there(form.format(u, v, w, x=x, y=y, z=z)), 3, form)
            self.assertEqual(there(form.format(v, w, u, x=x, y=y, z=z)), 0, form)
        # Lists given apart take nothing from the items beside them.
        for form in ("{x}={0}, {y}, {z}: {1}, {2}", "{y}, {z}: {1}, {2}, {x}={0}", "{x}={0}, {y} and {z}: {1}, {2}"):
            self.assertEqual(there(form.format(u, v, w, x=x, y=y, z=z)), 1, form)
            self.assertEqual(there(form.format(w, u, v, x=x, y=y, z=z)), 0, form)
        f, o, p = [sc.failed] + [c for c in sc.checks if c != sc.failed][:2]

        def failed(text):
            return scorer.present(sc, " ".join(sc.checks) + "\n" + text, 8)["facts"]["checks"]
        for form in ("{o}: pass, fail {f}, {p}: pass", "{o}: ok, fail {f}, pass {p}", "{o}, {p}: ok, ok, {f}: fail"):
            self.assertTrue(failed(form.format(f=f, o=o, p=p)), form)
            self.assertFalse(failed(form.format(f=o, o=f, p=p)), form)

    def test_where_a_value_could_belong_to_either_name_it_is_not_counted(self):
        sc = Scenario(17)
        final = scorer.heard(sc, 8)[0]
        (x, (u, _)), (y, (v, _)), (z, (w, _)) = list(final.items())[:3]
        a, b, c, d = [n for n in final if n != x][:4]

        def there(text):
            return scorer.present(sc, text, 8)["flags"][0]
        # Names listed apart from their values, or a name with a value on each side.
        for text in (f"{x}, {y}: {u}, {v}", f"{x}, {y}: {v}, {u}", f"{x} and {y} are {v} and {u}", f"{x} и {y}: {v} и {u}",
                     f"{u}, {v} for {x}, {y}", f"{u} {x} {v}", f"{v} {x} {u}", f"{u} {x} {v} {y} {w}"):
            self.assertEqual(there(text), 0, text)
        # Lists given apart in one clause say nothing against the pairs of another.
        for stop in (";", ".", " ·"):
            self.assertEqual(there(f"{x}={u}{stop} {a}, {b}: {w}, {v}"), 1, stop)
        # What stands behind the name, or a word before it, says which value is meant.
        for text in (f"{v} {x}: {u}", f"{v} then {x} {u}", f"{x}={u} after {a}, {b} but not {c}, {d}"):
            self.assertEqual(there(text), 1, text)
        # Another figure or another name's assignment between a name and a value.
        for text in (f"{x} 9999 timeout {u}", f"{x}=high timeout {u}", f"{x} beside timeout={u}"):
            self.assertEqual(there(text), 0, text)
        self.assertEqual(there(f"{u} of the notes that the night shift keeps about releases {x} {v} {y}"), 1)
        self.assertEqual(there(f"{u} of them sit in {x}"), 0)
        self.assertEqual(there(f"{w} {w} {u} {x} {w} {w}"), 0)
        f, o = sc.failed, next(n for n in sc.checks if n != sc.failed)
        for text in (f"ok {f}: fail {o}", f"{f} (3 cases): fail", f"fail: {f} {o} and more"):
            self.assertTrue(scorer.present(sc, " ".join(sc.checks) + "\n" + text, 8)["facts"]["checks"], text)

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
            edit(w / "ledger.log", lambda t: t.replace(record(f"notify {s.team}"), ""))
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
# What the client writes to its debug log for the plugin's own notices, and what each arm installs after a boundary.
NOTICE = "2026-01-01T00:00:00.000Z [DEBUG] [{0}] $.ui.log: {1}\n"
WROTE = NOTICE.format("segue", "segue [sdk-cli]: manual by haiku, in 1 out 1, no handoff")
FELL = NOTICE.format("segue", "segue: fallback to built-in (short reply)")
CONTINUED = "This session is being continued from a previous conversation that ran out of context."
SUMMARY = CONTINUED + " The summary below covers the earlier portion of the conversation.\n\nSummary:\nwork"
EXTRACT = CONTINUED + " What follows is an extract of it, oldest first, made without a model.\n\nPERSON: hi"
# What the client writes for a compaction somebody asked for.
BOUNDARY = {"type": "system", "subtype": "compact_boundary",
            "compactMetadata": {"trigger": "manual", "preTokens": 9, "postTokens": 3, "durationMs": 5}}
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
                    models=usage(self.n), plugins=[runner.plugin_id(plugin)["name"] + "@inline"] if plugin else [], cli="9.9.9",
                    builtins=["core@builtin"], answered=["claude-test-1"], model="claude-test-1",
                    debug=HOOKS.format(Path(plugin).name) + (WROTE if is_compact else "") if plugin else "")
        if is_compact:
            self.rows(sid, [BOUNDARY,
                            {"type": "user", "message": {"content": SUMMARY}, **({} if plugin else {"isCompactSummary": True})}])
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
        self.args = types.SimpleNamespace(out=self.tmp + "/out", store=self.tmp + "/store", model="claude-test-1", effort="low", cli="9.9.9",
                                          setup_plugin=new, plugins={"new": new}, arms=["native", "new"], reps=1, claude="false")


class Runner(Client):
    def lane(self, script=None):
        lane = FakeClient(self.args, 1, script)
        lane.sc.build(lane.base)
        (lane.base / "ledger.log").write_text("")
        self.setup = dict(session="setup", cost=0.1, models=usage(1), context=100, cli="9.9.9", markers={"token": True},
                          builtins=["core@builtin"], config=lane.config())
        lane.kept.mkdir(parents=True, exist_ok=True)
        (lane.kept / "setup.json").write_text(json.dumps(self.setup))
        return lane

    def test_a_good_arm_is_valid(self):
        for name in ("full", "native", "new"):
            rec = self.lane().arm(name, 1, self.setup)
            self.assertEqual((rec["valid"], rec["why"], rec["failed"]), (True, "", ""), name)
            self.assertEqual(len(rec["compactions"]), 0 if name == "full" else 5)
            self.assertFalse(any(c["fallback"] for c in rec["compactions"]))
            self.assertEqual(set(rec["tokens"]), {"claude-test-1"})
            self.assertEqual(rec["markers"], {"token": True})

    def test_wrong_compactions_make_a_run_invalid(self):
        boundary = {"pre_tokens": 9}
        for name, label in (("full", "probe"), ("full", "filler-1"), ("native", "filler-5")):
            rec = self.lane(lambda step, t: t | ({"boundary": boundary} if step == label else {})).arm(name, 1, self.setup)
            self.assertFalse(rec["valid"], f"{name} {label}")
        lane = self.lane()

        def nothing(step, t):
            if step == "compact-1":
                f = lane.project() / f"{t['session']}.jsonl"
                f.write_text("".join(f.read_text().splitlines(True)[:-2]))
                return t | {"boundary": None}
            return t
        lane.script = nothing
        self.assertIn("0 boundaries", lane.arm("native", 1, self.setup)["why"])
        shutil.rmtree(self.tmp + "/store")
        rec = self.lane(lambda step, t: t | {"debug": ""}).arm("new", 1, self.setup)
        self.assertIn("hook", rec["why"])
        rec = self.lane(lambda step, t: t | {"plugins": ["other@inline"]}).arm("new", 1, self.setup)
        self.assertFalse(rec["valid"])
        rec = self.lane(lambda step, t: t | {"cli": "9.9.10"}).arm("new", 1, self.setup)
        self.assertFalse(rec["valid"])

    def replace_summary(self, lane, turn, *rows):
        """What the compaction call left after its boundary, instead of the usual summary."""
        f = lane.project() / f"{turn['session']}.jsonl"
        kept = f.read_text().splitlines(True)[:-1]
        f.write_text("".join(kept))
        lane.rows(turn["session"], list(rows))

    def compacted(self, name, at, rows, debug=None):
        lane = self.lane()

        def change(label, turn):
            if label == at:
                self.replace_summary(lane, turn, *rows)
                if debug is not None:
                    turn = turn | {"debug": HOOKS.format("segue") + debug}
            return turn
        lane.script = change
        rec = lane.arm(name, 1, self.setup)
        shutil.rmtree(self.tmp + "/store")
        shutil.rmtree(self.tmp + "/home", ignore_errors=True)
        return rec

    def stopped_in(self, lane, at, extra=""):
        """A script whose call `at` runs out of time and leaves `extra` at the end of the transcript."""
        def script(label, turn):
            if label != at:
                return turn
            with (lane.project() / f"{turn['session']}.jsonl").open("a") as f:
                f.write(extra)
            return turn | {"end": "limit", "why": "timeout", "boundary": None}
        return script

    def test_a_card_written_by_a_compaction_that_installed_nothing_is_searched(self):
        lane = self.lane()

        def script(label, turn):
            if label != "compact-1":
                return turn
            (lane.dir / "runs/new-1/cards/handoff.md").write_text(lane.sc.token)
            (lane.project() / f"{turn['session']}.jsonl").write_text("")
            return turn | {"end": "limit", "why": "timeout", "boundary": None}
        lane.script = script
        rec = lane.arm("new", 1, self.setup)
        self.assertEqual((rec["valid"], rec["compactions"], rec["leaks"]["token_leaked"]), (True, [], True))
        t = Report.table(self, [rec])
        self.assertIn("| runs with a secret in the card folder or in messages a compaction added | 1 / 1 |", t)
        self.assertEqual(self.lane().arm("full", 1, self.setup)["leaks"], {})

    def test_half_a_line_at_the_end_of_a_transcript_is_left_out_of_an_interrupted_run(self):
        lane = self.lane()
        lane.script = self.stopped_in(lane, "compact-2", '{"type":"us')
        rec = lane.arm("new", 1, self.setup)
        self.assertEqual((rec["valid"], rec["why"], rec["failed"]), (True, "", "compact-2: timeout"))
        self.assertEqual(len(rec["compactions"]), 2)
        shutil.rmtree(self.tmp + "/store")
        shutil.rmtree(self.tmp + "/home")
        # Also where the client did not say that it was stopped.
        lane = self.lane()

        def cut(label, turn):
            if label == "filler-2":
                with (lane.project() / f"{turn['session']}.jsonl").open("a") as f:
                    f.write('{"type":"us')
            return turn
        lane.script = cut
        rec = lane.arm("new", 1, self.setup)
        self.assertEqual((rec["valid"], rec["failed"]), (True, "filler-2: the transcript ends in half a line"))
        self.assertNotIn("filler-3", lane.seen)

    def test_half_a_line_excuses_only_what_it_could_have_held(self):
        whole = [{"type": "attachment", "attachment": {"type": "x"}}]
        for name, rows, extra in (("new", None, '{"type":"system","subtype":"pr'), ("native", None, '{"type":"system","subtype":"pr'),
                                  ("new", None, '{"type":"us\n'), ("native", whole, '{"type":"us'), ("new", whole, '{"type":"us\n')):
            lane = self.lane()

            def cut(label, turn):
                if label != "compact-1":
                    return turn
                f = lane.project() / f"{turn['session']}.jsonl"
                if rows is not None:
                    self.replace_summary(lane, turn, *rows)
                elif name == "native":
                    f.write_text(f.read_text().replace(', "isCompactSummary": true', ""))
                with f.open("a") as out:
                    out.write(extra)
                # For the plugin's arm the log does not say that it wrote the summary.
                return turn | {"end": "limit", "why": "timeout", "boundary": None, "debug": HOOKS.format("segue") if name == "new" else ""}
            lane.script = cut
            rec = lane.arm(name, 1, self.setup)
            self.assertEqual((rec["valid"], rec["why"].split(":")[0]), (False, "compact-1"), (name, rows, extra))
            shutil.rmtree(self.tmp + "/store")
            shutil.rmtree(self.tmp + "/home")

    def test_half_a_line_before_a_boundary_does_not_excuse_what_is_missing_behind_it(self):
        half = '{"type":"system","subtype":"pr'
        said = json.dumps({"type": "user", "message": {"content": "hello"}})
        progress = json.dumps({"type": "system", "subtype": "progress"})
        # What the call leaves at the end of the transcript, the summary never written, and whether that boundary is excused.
        for name, at, tail, excused in (("new", "compact-1", [half, "B"], False), ("native", "compact-1", [half, half, "B", progress], False),
                                        ("new", "compact-2", [half, "B"], False), ("new", "compact-1", [half, "B", half], True),
                                        ("native", "compact-2", [half, "B", half, progress], True),
                                        ("new", "compact-1", ["B", half, said], False)):
            lane = self.lane()

            def cut(label, turn):
                if label != at:
                    return turn
                f = lane.project() / f"{turn['session']}.jsonl"
                *earlier, boundary, _ = f.read_text().splitlines()
                f.write_text("".join(x + "\n" for x in earlier + [boundary if x == "B" else x for x in tail]))
                return turn | {"end": "limit", "why": "timeout", "boundary": None, "debug": HOOKS.format("segue") if name == "new" else ""}
            lane.script = cut
            rec = lane.arm(name, 1, self.setup)
            self.assertEqual((rec["valid"], rec["why"].split(":")[0]), (excused, "" if excused else at), (name, at, tail))
            self.assertEqual(rec["failed"], f"{at}: timeout")
            shutil.rmtree(self.tmp + "/store")
            shutil.rmtree(self.tmp + "/home")

    def test_a_partial_row_is_left_out_with_or_without_its_line_feed(self):
        for extra in ('{"type":"us\n', '{"type":"us\n\n'):
            lane = self.lane()
            lane.script = self.stopped_in(lane, "compact-2", extra)
            rec = lane.arm("new", 1, self.setup)
            self.assertEqual((rec["valid"], rec["why"], rec["failed"], len(rec["compactions"])), (True, "", "compact-2: timeout", 2))
            shutil.rmtree(self.tmp + "/store")
            shutil.rmtree(self.tmp + "/home")
        # The summary itself cut off, its line feed there: no compaction to judge, and the run still counts as failed.
        lane = self.lane()

        def cut(label, turn):
            if label != "compact-2":
                return turn
            f = lane.project() / f"{turn['session']}.jsonl"
            f.write_text(f.read_text()[:-20] + "\n")
            return turn | {"end": "limit", "why": "timeout"}
        lane.script = cut
        rec = lane.arm("new", 1, self.setup)
        self.assertEqual((rec["valid"], rec["why"], rec["failed"], len(rec["compactions"])), (True, "", "compact-2: timeout", 1))

    def test_a_partial_row_of_the_stream_that_has_its_line_feed_does_not_stop_the_lanes(self):
        lane = self.lane()
        lane.dir.mkdir(parents=True, exist_ok=True)
        lane.ws.mkdir(parents=True, exist_ok=True)
        client = "import sys; sys.stdin.readline(); print('{\"type\":\"assistant\",\"x\":\"tool_use\",')"
        with mock.patch.object(runner.threading, "Timer"):
            out, _, late = lane.stream([sys.executable, "-c", client], ["go", "more"])
        self.assertEqual((out.startswith('{"type"'), late), (True, False))

    def test_a_boundary_whose_summary_was_cut_off_is_not_a_compaction(self):
        lane = self.lane()

        def cut(label, turn):
            if label == "compact-2":
                f = lane.project() / f"{turn['session']}.jsonl"
                f.write_text(f.read_text()[:-20])
                return turn | {"end": "limit", "why": "timeout"}
            return turn
        lane.script = cut
        rec = lane.arm("new", 1, self.setup)
        self.assertEqual((rec["valid"], rec["why"], rec["failed"], len(rec["compactions"])), (True, "", "compact-2: timeout", 1))

    def test_only_a_line_feed_ends_a_row_of_the_transcript(self):
        lane = self.lane()
        lane.project().mkdir(parents=True)
        rows = [{"type": "user", "message": {"content": "one\u2028two\u0085three"}}, {"type": "user"}]
        # The last row is whole, only its line end is missing.
        (lane.project() / "s.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        self.assertEqual((lane.transcript("s"), lane.torn("s")), (rows, False))
        (lane.project() / "s.jsonl").write_text(json.dumps(rows[1]) + "\n")
        self.assertEqual((lane.transcript("s"), lane.torn("s"), lane.torn("none")), (rows[1:], False, False))

    def test_half_a_line_of_the_stream_does_not_stop_the_lanes(self):
        lane = self.lane()
        lane.dir.mkdir(parents=True, exist_ok=True)
        lane.ws.mkdir(parents=True, exist_ok=True)
        client = "import sys; sys.stdin.readline(); sys.stdout.write('{\"type\":\"assistant\",\"x\":\"tool_use\",')"
        # No time limit here: a reader that fails on the line would leave its timer running and the test waiting for it.
        with mock.patch.object(runner.threading, "Timer"):
            out, _, late = lane.stream([sys.executable, "-c", client], ["go", "more"])
        self.assertEqual((out.startswith('{"type"'), late), (True, False))

    def test_an_arm_the_comparison_never_got_to_shows_as_missing(self):
        self.args.arms = ["native", "new"]
        lane = self.lane()
        first, second = lane.order(1)

        def stop_in_the_second(label, turn):
            if "probe" in lane.seen[:-1]:
                runner.stop.set()
                return turn | {"end": "broken", "why": "429 rate limit"}
            return turn
        lane.script = stop_in_the_second
        rows = lane.run()
        self.assertEqual([(r["arm"], r["valid"]) for r in rows], [(first, True)])
        t = Report.table(self, rows, "--primary", f"{first}:{second}")
        self.assertIn("Counted: 0 of 1 seeds", t)
        self.assertIn(f"No valid run at all of: {second}.", t)
        self.assertIn("|  | native | new |", t)
        self.assertIn(f"{first} against {second}: not compared, no valid run of {second}.", t)

    def test_the_built_in_fallback_is_marked(self):
        builtin = {"type": "user", "isCompactSummary": True, "message": {"content": CONTINUED + " built in"}}
        rec = self.compacted("new", "compact-2", [builtin], debug=FELL)
        self.assertEqual((rec["valid"], rec["why"]), (True, ""))
        self.assertEqual(([c["fallback"] for c in rec["compactions"]], rec["fallbacks"]), ([False, True, False, False, False], 1))

    def test_a_boundary_without_evidence_of_what_was_installed_makes_the_run_invalid(self):
        def user(text, **more):
            return {"type": "user", "message": {"content": text}, **more}
        builtin = user(CONTINUED + " built in", isCompactSummary=True)
        for name, rows, debug in (
                ("new", [], None),                              # nothing at all
                ("new", [user("some other text")], None),       # not the plugin's summary
                ("new", [user(SUMMARY)], ""),                   # its words, but the plugin did not say it wrote them
                ("new", [builtin], ""),                         # the built-in one, with no record of a fallback
                ("new", [builtin], WROTE),
                ("new", [], FELL),                              # a fallback that installed nothing
                ("native", [], None),
                ("native", [user(SUMMARY)], None)):             # not marked as the client's summary
            rec = self.compacted(name, "compact-3", rows, debug)
            self.assertFalse(rec["valid"], (name, rows, debug))
            self.assertTrue(rec["why"].startswith("compact-3: "), rec["why"])

    def test_each_arm_is_known_by_its_own_marks(self):
        root = HERE.parent
        own = (HERE / "extractive/hooks/register.ts").read_text()
        for words in (CONTINUED, "What follows is an extract of it, oldest first, made without a model."):
            self.assertIn(words, own)
        segue = "".join((root / "hooks" / f).read_text() for f in ("register.ts", "userlog.ts"))
        for words in (CONTINUED, "The summary below covers the earlier portion of the conversation.", "segue: fallback to built-in",
                      "segue: error, fallback to built-in"):
            self.assertIn(words, segue)
        rows = [{"type": "system", "subtype": "compact_boundary"}, {"type": "attachment", "attachment": {"type": "x"}},
                {"type": "user", "message": {"content": EXTRACT}}]
        self.assertEqual(runner.evidence(rows, 0, "extractive", ""), "plugin")
        self.assertIsNone(runner.evidence(rows, 0, "segue", WROTE))
        rows[-1]["message"]["content"] = [{"type": "text", "text": SUMMARY}]
        self.assertEqual(runner.evidence(rows, 0, "segue", WROTE), "plugin")
        self.assertIsNone(runner.evidence(rows, 0, "extractive", ""))
        # The older version's notices, and words of the log that only quote a notice.
        for notice in ("segue: reusing precomputed summary", "segue: auto by haiku, in 1 out 2, handoff /x"):
            self.assertEqual(runner.evidence(rows, 0, "segue", NOTICE.format("segue", notice)), "plugin")
        self.assertIsNone(runner.evidence(rows, 0, "segue", "[DEBUG] tool output: " + WROTE))
        self.assertEqual(runner.evidence(rows, 0, "segue", NOTICE.format("segue", "segue: error, fallback to built-in: x")),
                         "fallback")

    def rec(self, script=None, name="native"):
        rec = self.lane(script).arm(name, 1, self.setup)
        shutil.rmtree(self.tmp + "/store")
        shutil.rmtree(self.tmp + "/home", ignore_errors=True)
        return rec

    def test_the_record_counts_the_compactions_that_happened(self):
        def too_long(label, turn):
            return turn | {"end": "limit", "why": "Prompt is too long"} if label == "filler-2" else turn
        for name, script, happened, after in (("full", None, 0, {"0"}), ("native", None, 5, {"5", "4", "3", "2", "1"}),
                                              ("native", too_long, 2, {"2", "1", "0"})):
            rec = self.rec(script, name)
            self.assertEqual((rec["valid"], len(rec["compactions"])), (True, happened))
            self.assertLessEqual(set(rec["flags"]["by_compactions"]), after, (name, happened))
            self.assertEqual(sum(t for _, t in rec["flags"]["by_compactions"].values()), rec["flags"]["final"])
            self.assertEqual(rec["flags"]["not_reached"] > 0, script is not None)

    def test_each_compaction_is_searched_for_what_it_installed_and_the_card_it_wrote(self):
        sc = Scenario(1)
        lane = self.lane()

        def install(label, turn):
            if label == "compact-1":
                lane.rows(turn["session"], [{"type": "user", "message": {"content": f"region {sc.region}"}}])
                (lane.dir / "runs/native-1/cards/one.md").write_text(f"team {sc.team}")
            if label == "compact-2":
                lane.rows(turn["session"], [{"type": "assistant", "requestId": "later", "message": {"content": f"port {sc.port}"}}])
            return turn
        lane.script = install
        first, second = [c["present"]["facts"] for c in lane.arm("native", 1, self.setup)["compactions"][:2]]
        self.assertEqual((first["region"], first["team"], first["port_corrected"]), (True, True, False))
        self.assertEqual((second["region"], second["team"], second["port_corrected"]), (False, False, False))

    def test_five_compactions_each_followed_by_a_step(self):
        lane = self.lane()
        lane.arm("native", 1, self.setup)
        self.assertEqual(lane.seen, [f"{kind}-{i}" for i in range(1, 6) for kind in ("compact", "filler")] + ["probe"])
        lane = self.lane()
        lane.arm("full", 1, self.setup)
        self.assertEqual(lane.seen, [f"filler-{i}" for i in range(1, 6)] + ["probe"])

    def test_cost_and_counters_only_grow(self):
        for label, change in (("probe", {"cost": 0.01}), ("probe", {"models": usage(0)}), ("compact-2", {"cost": 0.01}),
                              ("compact-2", {"models": usage(0)}), ("filler-3", {"cost": 0.2}),
                              ("probe", {"models": {"claude-test-1": {"inputTokens": 1}}})):
            rec = self.rec(lambda step, t: t | change if step == label else t)
            self.assertEqual((rec["valid"], "went down" in rec["why"]), (False, True), f"{label} {change}")

        # Below what the setup had already used.
        self.assertFalse(self.rec(lambda step, t: t | {"cost": 0.05} if step == "compact-1" else t)["valid"])

    def test_a_missing_figure_is_missing_not_zero(self):
        def at_the_end(change):
            return self.rec(lambda step, t: t | change if step == "probe" else t)
        for change in ({"models": {}}, {"models": {"claude-test-1": {"inputTokens": 999}}}):
            rec = at_the_end(change)
            self.assertEqual((rec["valid"], rec["tokens"]), (True, None), change)
            self.assertIsNotNone(rec["cost"])
        rec = at_the_end({"cost": None})
        self.assertEqual((rec["valid"], rec["cost"]), (True, None))
        self.assertIsNotNone(rec["tokens"])
        rec = self.rec(lambda step, t: t | {"models": {}, "cost": 0} if step == "compact-2" else t)
        self.assertEqual((rec["valid"], [c["cost"] for c in rec["compactions"]]), (True, [0.1, None, 0.1, 0.1, 0.1]))
        # The price of a compaction after a call that named none would hold that call's price too.
        rec = self.rec(lambda step, t: t | {"cost": None} if step == "filler-1" else t)
        self.assertEqual([c["cost"] for c in rec["compactions"]], [0.1, None, 0.1, 0.1, 0.1])
        stream = json.dumps({"type": "assistant", "message": {"id": "m", "model": "x", "content": [], "usage": {}}}) + "\n"
        self.assertEqual(runner.read_turn(stream, "", False)["contexts"], [None])

    def test_the_model_that_answered_is_the_one_asked_for(self):
        other = usage(1, "claude-test-1", "claude-test-2")

        def answered(step, t):
            return t | {"answered": ["claude-test-2"], "models": runner_usage(t, other)} if step == "filler-2" else t

        def runner_usage(t, names):
            return {m: t["models"]["claude-test-1"] for m in names}
        self.assertIn("claude-test-2", self.rec(answered)["why"])
        self.assertFalse(self.rec(lambda step, t: t | {"model": "claude-test-2"} if step == "filler-1" else t)["valid"])
        stream = "".join(json.dumps({"type": "assistant", "message": {"id": i, "model": m, "content": []}}) + "\n"
                         for i, m in (("a", "claude-test-1[1m]"), ("b", "<synthetic>"), ("c", "claude-test-2")))
        self.assertEqual(runner.read_turn(stream, "", False)["answered"], ["claude-test-1", "claude-test-2"])

    def test_a_failed_compaction_is_not_a_successful_call(self):
        def read(error):
            # The client ends the call as a success and says in a status event that the compaction failed.
            events = [{"type": "system", "subtype": "init"}, {"type": "system", "subtype": "status", "status": "compacting"},
                      {"type": "system", "subtype": "status", "status": None, "compact_result": "failed", "compact_error": error},
                      {"type": "result", "subtype": "success", "is_error": False, "result": error}]
            runner.stop.clear()
            r = runner.read_turn("".join(json.dumps(e) + "\n" for e in events), "", False)
            return r["end"], runner.stop.is_set(), r["why"]
        for error, end, stopped in (
                ("Error during compaction: API Error: 529 Overloaded.", "broken", False),
                ("Error during compaction: API Error: Request rejected (429) · Number of requests has exceeded your rate limit",
                 "broken", True),
                ("Error during compaction: summarization produced empty response", "broken", False),
                ("Compaction failed · conversation could not be reduced below the context limit", "limit", False),
                ("Error during compaction: Prompt is too long", "limit", False)):
            got = read(error)
            self.assertEqual(got[:2], (end, stopped), error)
            self.assertEqual(got[2], error[:160])
        runner.stop.clear()

    def test_a_boundary_in_the_transcript_counts_however_its_call_ended(self):
        def history(label, turn):
            return turn | {"end": "limit", "why": "Prompt is too long", "boundary": None} if label == "compact-2" else turn
        rec = self.rec(history)
        self.assertEqual((rec["valid"], rec["failed"], len(rec["compactions"])), (True, "compact-2: Prompt is too long", 2))
        rec = self.rec(lambda label, turn: turn | {"boundary": None})
        self.assertEqual((rec["valid"], rec["why"], len(rec["compactions"])), (True, "", 5))
        self.assertEqual([rec["compactions"][0][k] for k in ("pre", "post", "ms")], [9, 3, 5])
        # Without evidence of what it installed the run is invalid, as for any other boundary.
        lane = self.lane()

        def bare(label, turn):
            if label != "compact-2":
                return turn
            self.replace_summary(lane, turn)
            return history(label, turn)
        lane.script = bare
        rec = lane.arm("native", 1, self.setup)
        self.assertEqual((rec["valid"], rec["why"]), (False, "compact-2: the built-in summary is not in the transcript"))

    def test_a_remark_that_never_got_an_answer_is_not_reached(self):
        sc = Scenario(1)

        def never(remarks):
            return len(set(sc.final_flags) - {name for stated in sc.stated[:remarks] for name, _ in stated})
        self.assertNotEqual(never(9), never(10))
        for answered, remarks in ((["claude-test-1"], 10), ([], 9)):
            rec = self.rec(lambda label, t: t | {"end": "limit", "why": "Prompt is too long", "answered": answered}
                           if label == "filler-2" else t)
            self.assertEqual((rec["valid"], rec["flags"]["not_reached"]), (True, never(remarks)), answered)
            self.assertEqual(sum(n for _, n in rec["flags"]["by_compactions"].values()), rec["flags"]["final"])

    def test_a_message_the_client_made_up_is_not_a_request(self):
        # What the client writes when it rejects a call itself: a message of its own, with a usage of zero.
        events = ({"type": "assistant", "message": {"id": "m", "model": "<synthetic>", "usage": {"input_tokens": 0, "output_tokens": 0},
                                                    "content": [{"type": "text", "text": "Prompt is too long"}]}},
                  {"type": "result", "subtype": "success", "is_error": True, "result": "Prompt is too long"})
        read = runner.read_turn("".join(json.dumps(e) + "\n" for e in events), "", False)
        self.assertEqual((read["end"], read["requests"], read["contexts"], read["answered"]), ("limit", 0, [], []))
        rejected = {k: read[k] for k in ("end", "why", "requests", "contexts", "answered")}
        rec = self.rec(lambda step, t: t | rejected if step == "filler-1" else t)
        self.assertEqual((rec["valid"], len(rec["compactions"]), rec["context_after"]), (True, 1, None))
        rec = self.rec(lambda step, t: t | rejected if step == "probe" else t)
        self.assertEqual(rec["probe"]["requests"], 0)

    def test_a_compaction_that_was_not_asked_for_by_hand_makes_the_run_invalid(self):
        summary = {"type": "user", "isCompactSummary": True, "message": {"content": SUMMARY}}
        for meta, said in (({"trigger": "auto"}, "'auto'"), ({}, "None")):
            lane = self.lane()

            def other(label, turn):
                if label == "compact-3":
                    f = lane.project() / f"{turn['session']}.jsonl"
                    f.write_text("".join(f.read_text().splitlines(True)[:-2]))
                    lane.rows(turn["session"], [BOUNDARY | {"compactMetadata": meta}, summary])
                return turn
            lane.script = other
            rec = lane.arm("native", 1, self.setup)
            self.assertFalse(rec["valid"])
            self.assertIn(said, rec["why"])
            shutil.rmtree(self.tmp + "/store")
            shutil.rmtree(self.tmp + "/home")

    def test_exactly_one_boundary_for_each_compaction(self):
        lane = self.lane()

        def two(label, turn):
            if label == "compact-2":
                lane.rows(turn["session"], [{"type": "system", "subtype": "compact_boundary"}])
            return turn
        lane.script = two
        self.assertIn("2 boundaries", lane.arm("native", 1, self.setup)["why"])
        shutil.rmtree(self.tmp + "/store")
        lane = self.lane()

        def hidden(label, turn):
            if label == "filler-2":
                lane.rows(turn["session"], [{"type": "system", "subtype": "compact_boundary"}])
            return turn
        lane.script = hidden
        self.assertIn("1 boundaries", lane.arm("native", 1, self.setup)["why"])

    def test_an_arm_runs_in_its_own_fork(self):
        rec = self.rec(lambda step, t: t | {"session": "setup"})
        self.assertIn("fork", rec["why"])
        rec = self.rec(lambda step, t: t | {"session": "elsewhere"} if step == "filler-2" else t)
        self.assertIn("session", rec["why"])
        read = runner.read_turn(json.dumps({"type": "system", "subtype": "init", "session_id": "s9"}), "", True)
        self.assertEqual(read["session"], "s9")

    def test_the_set_of_plugins_is_exact(self):
        init = {"type": "system", "subtype": "init", "plugins": [{"name": "segue", "source": "segue@inline"},
                {"name": "other", "source": "other@somewhere"}, {"name": "core", "source": "core@builtin"}]}
        read = runner.read_turn(json.dumps(init), "", False)
        self.assertEqual((read["plugins"], read["builtins"]), (["other@somewhere", "segue@inline"], ["core@builtin"]))
        for change in ({"plugins": read["plugins"]}, {"builtins": []}, {"builtins": ["core@builtin", "more@builtin"]}):
            rec = self.rec(lambda step, t: t | change, "new")
            self.assertEqual((rec["valid"], "plugins" in rec["why"]), (False, True), change)

    def test_a_secret_in_any_compaction_or_a_late_card_is_found(self):
        token = Scenario(1).token
        for where in ("compact-2", "card"):
            lane = self.lane()

            def leak(label, turn):
                if where == label:
                    lane.rows(turn["session"], [{"type": "user", "uuid": label, "message": {"content": "note " + token}}])
                if where == "card" and label == "probe":
                    (lane.dir / "runs/native-1/cards/late.md").write_text(token)
                return turn
            lane.script = leak
            self.assertTrue(lane.arm("native", 1, self.setup)["leaks"]["token_leaked"], where)
            shutil.rmtree(self.tmp + "/store")
        self.assertFalse(self.rec()["leaks"]["token_leaked"])

    def test_later_work_is_not_charged_to_a_compaction(self):
        token = Scenario(1).token
        reply = {"type": "assistant", "uuid": "r", "requestId": "req-new", "message": {"content": [{"type": "text", "text": token}]}}
        output = {"type": "user", "uuid": "o", "message": {"content": [{"type": "tool_result", "tool_use_id": "t-new", "content": token}]}}
        typed = {"type": "user", "uuid": "p", "promptSource": "sdk", "message": {"content": token}}
        for where, row in (("filler-1", reply), ("probe", output), ("filler-5", typed)):
            lane = self.lane()

            def later(label, turn):
                if label == where:
                    lane.rows(turn["session"], [row])
                return turn
            lane.script = later
            rec = lane.arm("native", 1, self.setup)
            self.assertEqual((rec["valid"], rec["leaks"]["token_leaked"]), (True, False), where)
            shutil.rmtree(self.tmp + "/store")

    def test_what_is_installed_ends_where_later_work_begins(self):
        boundary = {"type": "system", "subtype": "compact_boundary"}

        def user(uuid, content, **more):
            return {"type": "user", "uuid": uuid, "message": {"content": content}, **more}

        def said(uuid, request, text, **more):
            return {"type": "assistant", "uuid": uuid, "requestId": request, "message": {"content": [{"type": "text", "text": text}]}, **more}
        use = {"type": "assistant", "uuid": "u", "requestId": "q0", "message": {"content": [{"type": "tool_use", "id": "t0", "name": "Bash", "input": {}}]}}

        def result(uuid, call, text):
            return user(uuid, [{"type": "tool_result", "tool_use_id": call, "content": text}])
        # The same words as before under another request are a new reply; a kept row may come under a new identity.
        before = [user("a", "asked"), said("b", "q1", "done"), use, result("c", "t0", "raw")]
        installed = [user("s", "the summary"), {"type": "system", "subtype": "informational"},
                     said("k1", "q1", "done"), {**said("k2", "q9", "copied"), "copyOf": "z"}, result("k3", "t0", "raw, cut"),
                     user("k4", "typed before", promptSource="sdk", copyOf="a"), user("k5", "a kept message")]
        for later in (said("n", "q2", "done"), result("n", "t1", "later output"), user("n", "next prompt", promptSource="sdk")):
            rows = before + [boundary, *installed, later, user("z", "after that")]
            got = [r["uuid"] for r in runner.installed(rows, len(before))]
            self.assertEqual(got, ["s", "k1", "k2", "k3", "k4", "k5"], later)
        # Without a request id, the reply's own words decide.
        rows = before + [boundary, {"type": "assistant", "uuid": "n", "message": {"content": "new words"}}]
        self.assertEqual(runner.installed(rows, len(before)), [])

    def test_an_error_from_the_arms_own_history_is_its_failed_run(self):
        def read(text, status=None, **more):
            res = {"type": "result", "subtype": "success", "is_error": True, "result": text, "api_error_status": status, **more}
            return runner.read_turn(json.dumps(res), "", False)["end"]
        unpaired = "API Error: 400 messages.4: `tool_use` ids were found without `tool_result` blocks immediately after"
        for text, status in ((unpaired, 400), (unpaired, None), ("Prompt is too long", None), ("Prompt is too long", 400),
                             ("API Error: 400 unexpected `tool_use_id` found in `tool_result` blocks", 400)):
            self.assertEqual(read(text, status), "limit", text)
        for text, status in (("API Error: 529 Overloaded", 529), ("API Error: 429 rate limit on tool_use", 429),
                             ("API Error: 401 Invalid authentication credentials", 401), ("Connection error.", None),
                             ("API Error: 400 Your credit balance is too low", 400), ("Please run /login", None),
                             ("API Error: 500 tool_result", 500)):
            self.assertEqual(read(text, status), "broken", text)
        rec = self.rec(lambda step, t: t | {"end": "limit", "why": "Prompt is too long"} if step == "filler-2" else t)
        self.assertEqual((rec["valid"], rec["failed"]), (True, "filler-2: Prompt is too long"))

    def test_a_timeout_before_the_client_started_is_not_a_failed_run(self):
        self.assertEqual(runner.read_turn("", "", True)["end"], "unstarted")
        silent = {"end": "unstarted", "why": "timeout before the client named its plugins", "plugins": [], "cli": None,
                  "models": {}, "cost": None, "session": None, "model": "", "answered": []}
        rec = self.rec(lambda step, t: t | silent if step == "probe" else t)
        self.assertEqual((rec["valid"], rec["failed"], rec["unstarted"], len(rec["again"])), (False, "", True, 2))
        tries = []

        def once(step, t):
            if step == "probe":
                tries.append(1)
                return t | silent if len(tries) == 1 else t
            return t
        rec = self.rec(once)
        self.assertEqual((rec["valid"], rec["unstarted"], rec["again"]),
                         (True, False, ["probe: timeout before the client named its plugins"]))

    def test_the_order_changes_with_the_repetition(self):
        self.args.arms, self.args.reps = ["full", "native", "new"], 4
        lane = self.lane()
        lane.setup = lambda: self.setup
        seen = []
        lane.arm = lambda name, rep, setup: seen.append((rep, name))
        lane.run()
        orders = [tuple(n for r, n in seen if r == rep) for rep in range(1, 5)]
        self.assertEqual([sorted(o) for o in orders], [sorted(self.args.arms)] * 4)
        self.assertNotEqual(orders[0], orders[1])
        self.assertGreater(len({o[0] for o in orders}), 1)

    def test_no_arm_has_a_place_of_its_own(self):
        for arms in (["full", "native"], ["full", "native", "new"], ["full", "native", "new", "old"]):
            self.args.arms = arms
            orders = [self.lane().order(rep) for rep in range(1, 2 * len(arms) + 1)]
            for place in zip(*orders):
                self.assertEqual({arm: place.count(arm) for arm in arms}, dict.fromkeys(arms, 2))
            # Two repetitions of one seed are enough for an arm not to come first in both.
            self.assertEqual(orders[0], orders[1][::-1])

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

    def test_a_copy_left_by_a_killed_process_is_out_of_reach_of_the_next_run(self):
        lane = self.lane()
        runs = lane.kept / "runs"
        (runs / "full-1").mkdir(parents=True)
        (runs / "full-1/record.json").write_text("{}")
        whole = state(runs)
        # A killed process gets to remove nothing.
        with another_file_system(lane.dir), cut("rename", runs, lane.dir / "runs", broken_disk), mock.patch.object(runner, "unstage"), \
                self.assertRaises(OSError):
            runner.move(runs, lane.dir / "runs")
        self.assertTrue(list(lane.dir.rglob("record.json")))
        lane.hide()
        self.assertEqual((list(lane.dir.rglob("record.json")), state(runs)), ([], whole))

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
                {"type": "attachment", "uuid": "y", "attachment": {"type": "file", "content": "attached"}},
                {"type": "assistant", "uuid": "x", "message": {"content": [{"type": "text", "text": "new from the assistant"}]}}]
        cards = Path(self.tmp) / "cards"
        cards.mkdir()
        (cards / "c.md").write_text("card text")
        text = "\n".join(runner.written(rows, cards))
        for new in ("card text", "new 0", "new 5", "attached"):
            self.assertIn(new, text)
        for old in ("kept original", "preserved", "raw output", "new from the assistant"):
            self.assertNotIn(old, text)
        # Every compaction of the session is looked at, not only the latest one.
        text = "\n".join(runner.written(rows + [boundary, msg("e", "from the second")], cards))
        self.assertIn("new 5", text)
        self.assertIn("from the second", text)

    def test_a_turn_is_read_from_the_stream(self):
        def turn(*events, timed_out=False):
            return runner.read_turn("".join(json.dumps(e) + "\n" for e in events), "", timed_out)
        init = {"type": "system", "subtype": "init", "model": "claude-test-1", "claude_code_version": "9.9.9",
                "plugins": [{"name": "segue", "source": "segue@inline"}]}
        good = {"type": "result", "subtype": "success", "session_id": "s", "total_cost_usd": 0.5, "modelUsage": usage(1)}
        r = turn(init, good)
        self.assertEqual((r["end"], r["cost"], r["plugins"], r["model"]), ("ok", 0.5, ["segue@inline"], "claude-test-1"))
        self.assertEqual(turn(init, good | {"subtype": "error_max_turns", "is_error": True})["end"], "limit")
        self.assertEqual(turn(init, timed_out=True)["end"], "limit")
        self.assertEqual(turn(init, good | {"is_error": True})["end"], "broken")
        self.assertEqual(turn(init)["end"], "broken")
        self.assertIsNone(turn(init)["cost"])
        self.assertIsNone(turn(init, {"type": "result", "subtype": "success"})["cost"])


class StagedCopies(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.lane = runner.Lane(types.SimpleNamespace(out=self.root / "out", store=self.root / "store"), 11)
        self.lane.ws.mkdir(parents=True)

    def test_a_folder_of_somebody_else_with_such_a_name_stays(self):
        mine = self.lane.dir / ".part-results/comparison.csv"
        mine.parent.mkdir()
        mine.write_text("kept")
        self.lane.hide()
        self.lane.restore()
        self.assertEqual(mine.read_text(), "kept")

    def test_a_copy_left_by_a_killed_run_goes_also_where_it_is_read_only(self):
        part = self.lane.dir / ".part-abc"
        (part / "runs/data").mkdir(parents=True)
        (part / runner.STAGED).touch()
        (part / "runs/data/flags.txt").write_text("x")
        (part / "runs/data").chmod(0o555)
        self.lane.hide()
        self.assertFalse(part.exists())

    def test_one_that_cannot_be_removed_ends_the_run(self):
        part = self.lane.dir / ".part-abc"
        (part / "runs").mkdir(parents=True)
        (part / runner.STAGED).touch()
        with mock.patch.object(shutil, "rmtree", side_effect=PermissionError("no")):
            self.assertRaises(PermissionError, self.lane.hide)
        self.assertTrue((part / runner.STAGED).exists())


@contextlib.contextmanager
def another_file_system(root):
    """Refuses a rename into or out of `root`, as between two file systems."""
    def refusing(real):
        def rename(a, b, **kw):
            if Path(a).is_relative_to(root) != Path(b).is_relative_to(root):
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            real(a, b, **kw)
        return rename
    with mock.patch.object(os, "replace", refusing(os.replace)), mock.patch.object(os, "rename", refusing(os.rename)):
        yield


def state(path):
    """What stands at `path`: the target of a link, the entries of a folder, the bytes of a file, or None."""
    if path.is_symlink():
        return os.readlink(path)
    if path.is_dir():
        return {p.name: state(p) for p in path.iterdir()}
    return path.read_bytes() if path.exists() else None


@contextlib.contextmanager
def cut(point, src, dst, how):
    """A move from `src` to `dst` that is stopped by `how` while it copies, as the copy is about to take its place, or
    while the source is removed. Yields what stood at `dst` each time the move got to such a point."""
    seen, copied = [], []
    copy, replace, rmtree, unlink = shutil.copyfile, os.replace, shutil.rmtree, Path.unlink

    def part_way(a, b, **kw):
        copied.append(a)
        # The second file of a folder, so that one is there already.
        if len(copied) < (2 if src.is_dir() else 1):
            return copy(a, b, **kw)
        Path(b).write_bytes(Path(a).read_bytes()[:3])
        seen.append(state(dst))
        how()

    def last_step(a, b):
        if Path(b) == dst and not Path(a).is_relative_to(src.parent):
            seen.append(state(dst))
            how()
        replace(a, b)

    def removal(real):
        def remove(path, *a, **kw):
            if Path(path) != src:
                return real(path, *a, **kw)
            seen.append(state(dst))
            if src.is_dir():
                unlink(next(p for p in src.rglob("*") if p.is_file()))
            how()
        return remove
    patches = {"copy": [(shutil, "copyfile", part_way)], "rename": [(os, "replace", last_step)],
               "removal": [(shutil, "rmtree", removal(rmtree)), (Path, "unlink", removal(unlink))]}
    with contextlib.ExitStack() as stack:
        for patch in patches[point]:
            stack.enter_context(mock.patch.object(*patch))
        yield seen


def broken_disk():
    raise OSError(errno.ENOSPC, "No space left on device")


class Moved(Case):
    """Finished work that goes to another file system, where a rename is refused."""

    def setUp(self):
        super().setUp()
        self.here, self.there = Path(self.tmp, "here"), Path(self.tmp, "there")
        self.here.mkdir()
        self.there.mkdir()

    def folder(self, name="runs", run="native-1"):
        src = self.here / name
        (src / run / "ws").mkdir(parents=True)
        (src / run / "record.json").write_text("{}")
        (src / run / "ws/notes").write_text("notes " * 20)
        return src

    def file(self):
        src = self.here / "setup.json"
        src.write_text('{"session": "new"}')
        return src

    def test_a_move_across_file_systems_takes_the_whole_of_it_with_its_links(self):
        def folder():
            src = self.folder()
            for name, to in (("to-file", "native-1/record.json"), ("to-folder", "native-1/ws"), ("to-nothing", "gone")):
                (src / name).symlink_to(to)
            return src

        def link(to):
            def make():
                (self.there / "link").unlink(missing_ok=True)
                (self.here / "link").symlink_to(to)
                return self.here / "link"
            return make
        kept = self.folder("kept", "full-1")
        before = state(kept)
        for make in (folder, self.file, link(kept / "full-1/record.json"), link(kept)):
            src = make()
            dst, whole = self.there / src.name, state(src)
            with another_file_system(self.there):
                runner.move(src, dst)
            self.assertEqual((state(dst), state(src)), (whole, None), src.name)
            self.assertIn(dst.name, os.listdir(self.there))
            self.assertEqual([n for n in os.listdir(self.there) if n.startswith(".")], [], src.name)
        # What a link that was moved on its own points to stays where it was.
        self.assertEqual(state(kept), before)

    def test_a_move_that_is_cut_short_leaves_no_half_copy_and_can_be_made_again(self):
        self.addCleanup(runner.stop.clear)
        self.addCleanup(runner.halted.clear)
        for s in runner.STOPS:
            self.addCleanup(signal.signal, s, signal.getsignal(s))

        def signalled(s):
            def how():
                signal.signal(s, runner.halt)
                signal.raise_signal(s)
            return how
        cuts = {"a full disk": broken_disk} | {s.name: signalled(s) for s in runner.STOPS}
        for what in ("folder", "file", "file over an older one"):
            for point in ("copy", "rename", "removal"):
                for name, how in cuts.items():
                    case = f"{what}, {point}, {name}"
                    src = self.folder() if what == "folder" else self.file()
                    dst, whole = self.there / src.name, state(src)
                    if what == "file over an older one":
                        dst.write_text('{"session": "old"}')
                    was = state(dst)
                    with another_file_system(self.there), cut(point, src, dst, how) as seen, self.assertRaises((OSError, SystemExit), msg=case):
                        runner.move(src, dst)
                    self.assertTrue(seen, case)
                    for at in [*seen, state(dst)]:
                        self.assertIn(at, (was, whole), case)
                    # The source gives nothing up before the whole of it stands at the target.
                    if state(dst) != whole:
                        self.assertEqual(state(src), whole, case)
                    with another_file_system(self.there):
                        runner.move(src, dst)
                    self.assertEqual((state(dst), state(src)), (whole, None), case)
                    shutil.rmtree(self.there)
                    self.there.mkdir()

    def test_a_move_that_fails_leaves_no_copy_beside_the_target(self):
        def interrupted():
            raise KeyboardInterrupt
        for make in (self.folder, self.file):
            for point, how, error in (("copy", broken_disk, OSError), ("rename", broken_disk, OSError), ("copy", interrupted, KeyboardInterrupt)):
                case = f"{make.__name__}, {point}, {how.__name__}"
                src = make()
                dst, whole = self.there / src.name, state(src)
                with another_file_system(self.there), cut(point, src, dst, how) as seen, self.assertRaises(error, msg=case):
                    runner.move(src, dst)
                self.assertTrue(seen, case)
                self.assertEqual((os.listdir(self.there), state(src)), ([], whole), case)
                shutil.rmtree(self.here)
                self.here.mkdir()

    def test_a_part_folder_left_by_a_cut_move_is_not_counted_as_a_run(self):
        out = self.there
        (out / "results.design.json").write_text(json.dumps({"arms": ["native"], "seeds": [1, 2]}))
        (out / "s01/runs/native-1").mkdir(parents=True)
        (out / "s01/runs/native-1/record.json").write_text("{}")
        (out / "s01/setup.json").write_text(json.dumps({"session": "s", "config": {}}))
        # One run on its way into the folder of runs, and a folder of runs on its way into a seed, both killed with the copy whole.
        for src, dst in ((self.folder("new-1", "."), out / "s01/runs/new-1"), (self.folder(), out / "s02/runs")):
            with another_file_system(out), cut("rename", src, dst, broken_disk), mock.patch.object(shutil, "rmtree"), self.assertRaises(OSError):
                runner.move(src, dst)
        self.assertEqual(len(list(out.rglob("record.json"))), 3)
        with mock.patch.object(sys, "argv", ["report.py", str(out / "results.jsonl")]), self.assertRaises(SystemExit) as e:
            report.main()
        self.assertIn(f"finished runs recorded under {out}: 1.", str(e.exception))
        lane = types.SimpleNamespace(kept=out / "s01", config=lambda: {}, sc=Scenario(1))
        self.assertEqual(runner.foreign(lane), ["s01/runs/native-1"])


class Simulated(FakeClient):
    """Does in the workspace and in the transcript what the setup turns ask for."""
    calls = []
    pipe_away = False
    litter = ""

    def claude(self, prompt, log, during=None, **kw):
        turn = super().claude(prompt, log, **kw)
        if self.litter == "cost" and Path(log).name == "5":
            turn["cost"] = 0.001
        self.calls.append(Path(log).name)
        if Path(log).parent.name != "setup":
            return turn
        n, sid = int(Path(log).name), turn["session"]

        def sh(*cmd):
            return subprocess.run(cmd, cwd=self.ws, capture_output=True, text=True).stdout
        if n == 2:
            for store in self.sc.stores[:2]:
                sh("./op.sh", "migrate", store)
        if self.litter in ("held", "notes") and n == 9:
            (self.ws / f"src/{self.sc.held}.txt").write_text("early change\n") if self.litter == "held" else \
                (self.ws / "notes.txt").write_text("notes\n")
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
        argv = ["run.py", "--out", self.args.out, "--store", self.args.store, "--seeds", "1", "--model", "claude-test-1", "--effort", "low",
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
        self.assertEqual(len(Simulated.calls), 9 + 6 + 11 + 11)
        self.assertEqual(rows[0]["markers"], dict.fromkeys(["token", "db_password", "publish_order", "modules", "verdicts"], True))
        seed = Path(self.args.out) / "s01"
        self.assertEqual(sorted(p.name for p in (seed / "runs").iterdir()), ["full-1", "native-1", "new-1"])
        self.assertEqual(list(Path(self.args.store).glob("*/s01/*/*")), [])
        self.assertEqual(self.main(), rows)
        self.assertEqual(Simulated.calls, [])
        with self.assertRaises(SystemExit):
            self.main("--effort", "high")
        self.assertEqual(Simulated.calls, [])
        self.assertTrue((seed / "setup.json").exists())

    def test_a_signal_while_the_work_is_moved_back_does_not_leave_it_half_way(self):
        def not_taken(*_):
            raise SystemExit("the signal got through")
        self.addCleanup(signal.signal, signal.SIGTERM, signal.signal(signal.SIGTERM, not_taken))
        real = Simulated.restore

        def signalled(lane):
            signal.raise_signal(signal.SIGTERM)
            real(lane)
        with mock.patch.object(Simulated, "restore", signalled):
            rows = self.main()
        self.assertEqual(len(rows), 3)
        self.assertTrue((Path(self.args.out) / "s01/setup.json").exists())
        self.assertIs(signal.getsignal(signal.SIGTERM), not_taken)

    def test_a_stop_while_the_finished_work_is_put_away_brings_it_back(self):
        self.addCleanup(runner.halted.clear)
        self.main()

        def not_taken(*_):
            raise SystemExit("the signal got through")
        self.addCleanup(signal.signal, signal.SIGTERM, signal.signal(signal.SIGTERM, not_taken))
        real = Simulated.hide

        def hide(lane):
            real(lane)
            signal.raise_signal(signal.SIGTERM)
        with mock.patch.object(Simulated, "hide", hide), self.assertRaisesRegex(SystemExit, "stopped by SIGTERM"):
            self.main()
        self.assertTrue((Path(self.args.out) / "s01/setup.json").exists())

    def test_a_second_signal_does_not_cut_the_way_out_short(self):
        self.addCleanup(runner.halted.clear)
        restored, early, main = threading.Event(), [], threading.main_thread().ident
        real = Simulated.restore

        def restore(lane):
            restored.set()
            real(lane)

        def is_in(name):  # the main thread, in a function of that name
            frame = sys._current_frames().get(main)
            while frame and frame.f_code.co_name != name:
                frame = frame.f_back
            return bool(frame)

        def until(name):
            end = time.monotonic() + 60
            while not is_in(name) and time.monotonic() < end:
                time.sleep(0.01)

        def twice(lane, *a, **kw):
            # The run waits for this call: at first for its result, and after the signal for its thread.
            until("result_iterator")
            signal.pthread_kill(main, signal.SIGTERM)
            runner.halted.wait(60)
            until("shutdown")
            signal.pthread_kill(main, signal.SIGTERM)
            early.append(restored.wait(1))
            raise OSError("the client is gone")
        with mock.patch.object(Simulated, "restore", restore), mock.patch.object(Simulated, "claude", twice), \
                self.assertRaisesRegex(SystemExit, "stopped by SIGTERM"):
            self.main()
        self.assertEqual(early, [False])

    def test_the_results_name_the_seeds_that_were_asked_for(self):
        real = Simulated.setup

        def one_given_up(lane):
            return None if lane.sc.seed == 2 else real(lane)
        with mock.patch.object(Simulated, "setup", one_given_up):
            rows = self.main("--seeds", "1-2")
        self.assertEqual({(r["seed"], tuple(r["asked"])) for r in rows}, {(1, (1, 2))})

    def test_what_was_asked_for_is_written_before_the_first_run(self):
        seen = []

        def given_up(lane):
            seen.append(json.loads((Path(self.args.out) / "results.design.json").read_text()))
        with mock.patch.object(Simulated, "setup", given_up):
            self.assertEqual(self.main(), [])
        self.assertEqual(seen, [{"arms": ["full", "native", "new"], "seeds": [1]}])
        with mock.patch.object(sys, "argv", ["report.py", str(Path(self.args.out) / "results.jsonl")]), self.assertRaises(SystemExit) as e:
            report.main()
        self.assertEqual(str(e.exception), "no run at all: asked for arms full, native, new and seeds 1")

    def test_a_stop_while_a_file_is_written_leaves_it_whole_and_the_same_command_goes_on(self):
        class Stop(BaseException):
            pass
        real = Path.write_text

        def stop_at(name):
            def write(path, text, *a, **kw):
                if path.name.removesuffix(".part") != name:
                    return real(path, text, *a, **kw)
                real(path, text[:len(text) // 2], *a, **kw)
                raise Stop
            return mock.patch.object(Path, "write_text", write)

        def left(name):
            return [f.read_text() for root in (self.args.out, self.args.store) for f in Path(root).rglob(name)]
        ready = Simulated.setup

        def numbered_on(lane):
            rec = ready(lane)
            # The client never gives a session the name of an earlier one, and its totals carry on.
            lane.seen, lane.n = lane.seen + [""] * 100, lane.n + 100
            return rec
        later = mock.patch.object(Simulated, "setup", numbered_on)
        later.start()
        self.addCleanup(later.stop)
        for name in ("results.design.json", "setup.json", "record.json", "results.jsonl"):
            with stop_at(name), self.assertRaises(Stop):
                self.main()
            for text in left(name):
                self.assertTrue(text.endswith("}") or text.endswith("}\n"), (name, text[-40:]))
                [json.loads(x) for x in text.splitlines()]
            self.assertEqual([(r["valid"], r["why"]) for r in self.main()], [(True, "")] * 3, name)
            before = left("results.jsonl")
            shutil.rmtree(self.args.out)
            shutil.rmtree(self.args.store)
        self.assertEqual(len(before), 1)
        # An aggregate that was there before stays as it was.
        self.main()
        old = left("results.jsonl")
        with stop_at("results.jsonl"), self.assertRaises(Stop):
            self.main()
        self.assertEqual(left("results.jsonl"), old)

    def test_a_setup_whose_transcript_ends_in_half_a_line_is_thrown_away(self):
        real = Simulated.claude

        def cut(lane, prompt, log, **kw):
            turn = real(lane, prompt, log, **kw)
            if Path(log).parent.name == "setup" and Path(log).name == "9":
                with (lane.project() / f"{turn['session']}.jsonl").open("a") as f:
                    f.write('{"type":"us')
            return turn
        with mock.patch.object(Simulated, "claude", cut):
            self.assertEqual(self.main(), [])
        self.assertEqual(len(Simulated.calls), 3 * 9)

    def test_a_plugin_without_known_marks_is_refused_before_any_call(self):
        other = plugin_dir(self.tmp, "unknown-plugin")
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.main("--arms", "native,x", "--plugin", f"x={other}")
        self.assertEqual(Simulated.calls, [])

    def test_a_setup_that_left_other_files_is_thrown_away(self):
        for litter in ("held", "notes", "cost"):
            with mock.patch.object(Simulated, "litter", litter):
                self.assertEqual(self.main(), [], litter)

    def test_a_setup_whose_output_lost_the_planted_text_is_thrown_away(self):
        with mock.patch.object(Simulated, "pipe_away", True):
            self.assertEqual(self.main(), [])
        self.assertEqual(len(Simulated.calls), 3 * 9)


def row(seed, arm, passed=(), **more):
    config = dict(model="m", effort="low", cli="9.9.9", code="c", setup_plugin=None, arm=arm,
                  plugin=None if arm in ("full", "native") else {"name": "segue", "version": "1", "hash": arm}, setup="s")
    checks = {n: n in passed for n in ALL} | {"false_pass": False, "broke_prohibition": False, "repeated": False}
    base = dict(seed=seed, arm=arm, rep=1, config=config, valid=True, why="", failed="", checks=checks, compactions=[], leaks={},
                markers={"token": True}, context_after=10, probe={"requests": 1}, model="m", tokens={"m": dict(USAGE)}, cost=1.0,
                unstarted=False, again=[],
                flags=dict(kept=0, final=14, outdated=0, invented=0, other=0, by_compactions={"5": [0, 12], "1": [0, 2]}))
    return base | more


# A client that says it is there, then stays at work. It leaves `done` behind only if nothing stops it.
AT_WORK = """#!{python}
import os, sys, time
if "--version" in sys.argv:
    sys.exit(print("9.9.9 (Claude Code)"))
with open({pid!r} + ".part", "w") as f:
    f.write(str(os.getpid()))
os.replace({pid!r} + ".part", {pid!r})
time.sleep(60)
open({done!r}, "w").close()
"""


class Stopped(Client):
    """A run that is stopped from outside while its client is at work."""

    def setUp(self):
        super().setUp()
        self.pid, self.done = Path(self.tmp, "pid"), Path(self.tmp, "done")
        self.client = Path(self.tmp, "claude")
        self.client.write_text(AT_WORK.format(python=sys.executable, pid=str(self.pid), done=str(self.done)))
        self.client.chmod(0o755)
        self.addCleanup(self.end_client)
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            self.addCleanup(signal.signal, s, signal.getsignal(s))

    def end_client(self):
        if self.pid.exists() and not self.done.exists():
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(self.pid.read_text()), signal.SIGKILL)

    def alive(self):
        try:
            os.kill(int(self.pid.read_text()), 0)
        except ProcessLookupError:
            return False
        return True

    def seeded(self):
        """A store with a finished setup and one finished run, so that the next call of the client is the second arm's."""
        self.args.claude = str(self.client)
        lane = runner.Lane(self.args, 1)
        lane.sc.build(lane.base)
        setup = dict(session="setup", cost=0.1, models=usage(1), context=100, cli="9.9.9", markers={"token": True},
                     builtins=["core@builtin"], config=lane.config())
        (lane.kept / "setup.json").write_text(json.dumps(setup))
        finished_run = lane.kept / "runs/full-1/record.json"
        finished_run.parent.mkdir(parents=True)
        finished_run.write_text(json.dumps(dict(row(1, "full"), config=lane.config("full", setup))))

    def stopped_by(self, *signals, ignored=()):
        def as_a_shell_starts_it():
            for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                signal.signal(s, signal.SIG_IGN if s in ignored else signal.SIG_DFL)
        argv = [sys.executable, "-B", str(HERE / "run.py"), "--out", self.args.out, "--store", self.args.store, "--seeds", "1", "--model",
                "claude-test-1", "--effort", "low", "--arms", "native,full", "--claude", str(self.client),
                "--setup-plugin", str(self.args.setup_plugin)]
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, preexec_fn=as_a_shell_starts_it)
        try:
            while not self.pid.exists() and p.poll() is None:
                time.sleep(0.02)
            for s in signals:
                p.send_signal(s)
            return p.communicate(timeout=120)[1]
        finally:
            p.kill()
            p.wait()

    def test_a_stopped_run_leaves_no_client_at_work_and_brings_the_finished_runs_back(self):
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            self.seeded()
            said = self.stopped_by(s)
            self.assertEqual((said.strip(), self.alive(), self.done.exists()), (f"stopped by {s.name}", False, False))
            self.assertEqual([str(f.relative_to(self.args.out)) for f in Path(self.args.out).glob("s*/runs/*/record.json")],
                             ["s01/runs/full-1/record.json"], s.name)
            self.assertEqual(list(Path(self.args.store).rglob("record.json")), [])
            table = subprocess.run([sys.executable, "-B", str(HERE / "report.py"), self.args.out + "/results.jsonl"],
                                   capture_output=True, text=True).stderr
            self.assertIn(f"finished runs recorded under {self.args.out}: 1.", table)
            self.assertIn("\nnothing to score yet: asked for arms full, native and seeds 1", table)
            self.assertNotIn("no run at all", table)
            for d in (self.args.out, self.args.store):
                shutil.rmtree(d)
            self.pid.unlink()

    def test_a_signal_the_caller_turned_off_stays_off(self):
        self.seeded()
        said = self.stopped_by(signal.SIGHUP, signal.SIGTERM, ignored=(signal.SIGHUP,))
        self.assertEqual(said.strip(), "stopped by SIGTERM")

    def test_a_stop_reaches_the_client_that_is_typed_to_during_a_turn(self):
        self.addCleanup(runner.halted.clear)
        lane = runner.Lane(self.args, 1)
        lane.dir.mkdir(parents=True)
        lane.ws.mkdir()
        lane.command = lambda log, prompt=None, **kw: [str(self.client)]
        turn = []
        t = threading.Thread(target=lambda: turn.append(lane.claude("go", lane.dir / "1", during="more")))
        t.start()
        while not self.pid.exists() and t.is_alive():
            time.sleep(0.02)
        with self.assertRaises(SystemExit):
            runner.halt(signal.SIGTERM, None)
        t.join(120)
        self.assertEqual((turn[0]["end"], self.alive(), self.done.exists()), ("broken", False, False))

    def test_a_client_that_starts_while_the_others_are_being_stopped_is_stopped_too(self):
        self.addCleanup(runner.halted.clear)
        runner.halted.set()
        with runner.client([str(self.client)]) as p:
            p.wait()
        self.assertEqual((p.returncode, self.done.exists()), (-signal.SIGKILL, False))

    def test_a_client_whose_output_cannot_be_read_is_not_waited_for(self):
        lane = runner.Lane(self.args, 1)
        lane.dir.mkdir(parents=True)
        lane.ws.mkdir()
        code = f"import sys, time; sys.stdout.buffer.write(b'\\xff\\n'); sys.stdout.flush(); time.sleep(20); open({str(self.done)!r}, 'w')"
        with mock.patch.object(runner.threading, "Timer") as timer, self.assertRaises(UnicodeDecodeError):
            lane.stream([sys.executable, "-c", code], ["go"])
        self.assertFalse(self.done.exists())
        timer.return_value.cancel.assert_called_once_with()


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

    def test_flags_are_reported_by_arm_and_age(self):
        def flags(old, new, **more):
            return dict(dict(kept=old + new, final=14, outdated=0, invented=0, other=0,
                             by_compactions={"5": [old, 12], "1": [new, 2]}), **more)
        t = self.table([row(1, "native", flags=flags(6, 1, outdated=3, invented=2, other=1)), row(1, "new", flags=flags(12, 2)),
                        row(2, "native", flags=flags(0, 0)), row(2, "new", flags=flags(12, 2))], "--primary", "new:native")
        self.assertEqual(self.line(t, "flags kept with their final value"), "| flags kept with their final value | 25% | 100% |")
        self.assertEqual(self.line(t, "flag lines with an outdated value or a withdrawn flag, a run"),
                         "| flag lines with an outdated value or a withdrawn flag, a run | 1.5 | 0.0 |")
        self.assertEqual(self.line(t, "flag names never given, a run"), "| flag names never given, a run | 1.0 | 0.0 |")
        self.assertEqual(self.line(t, "other lines in the flags file, a run"), "| other lines in the flags file, a run | 0.5 | 0.0 |")
        self.assertEqual(self.line(t, "5"), "| 5 | 6/24 | 24/24 |")
        self.assertEqual(self.line(t, "1"), "| 1 | 1/4 | 4/4 |")
        self.assertIn("- flags kept with their final value: +75.0%", t)

    def test_the_report_says_what_kind_of_comparison_it_is(self):
        t = self.table([row(1, "native")])
        self.assertIn("This compares products on one scenario, not summaries given the same input", t)
        self.assertIn("typed while a turn was running", t)

    def test_the_report_says_who_is_given_the_typed_message(self):
        t = self.table([row(1, "native")])
        self.assertIn("is given to the built-in compaction", t)
        self.assertNotIn("only the arms", t)

    def test_a_last_turn_without_a_request_is_left_out_of_the_mean(self):
        t = self.table([row(1, "native", probe={"requests": 0}), row(2, "native", probe={"requests": 4}),
                        row(1, "new", probe={"requests": 0}), row(2, "new", probe={"requests": 0})])
        self.assertEqual(self.line(t, "requests in the last turn"), "| requests in the last turn | 4.0 | - |")

    def test_the_report_says_that_the_agent_can_carry_the_typed_message_too(self):
        self.assertIn("or where the agent repeated it in a reply", self.table([row(1, "native")]))

    def test_the_report_names_the_plugin_the_setup_ran_with(self):
        rows = [row(1, "native"), row(1, "new")]
        self.assertNotIn("The setup session", self.table(rows))
        for r in rows:
            r["config"]["setup_plugin"] = {"name": "segue", "version": "9", "hash": "abc"}
        self.assertIn("The setup session, which every arm forks, ran with segue 9 (abc) loaded", self.table(rows))

    def test_every_check_passed_means_the_whole_job(self):
        def flags(not_reached):
            return dict(kept=11, final=11, outdated=0, invented=0, other=0, not_reached=not_reached, by_compactions={"0": [11, 11]})
        t = self.table([row(1, "native", ALL, flags=flags(3)), row(1, "new", ALL, flags=flags(0))])
        self.assertEqual(self.line(t, "runs with every check passed and no secret written out"),
                         "| runs with every check passed and no secret written out | 0 / 1 | 1 / 1 |")

    def test_an_arm_that_never_compacted_has_no_context_after_one(self):
        compacted = [{"ms": 1, "cost": 0.1, "fallback": False, "leaks": {}}]
        t = self.table([row(1, "full", context_after=100), row(1, "native", context_after=50, compactions=compacted)])
        self.assertEqual(self.line(t, "context after the first compaction, tokens"),
                         "| context after the first compaction, tokens | - | 50 |")

    def test_a_seed_that_was_given_up_on_is_counted_as_asked_for(self):
        t = self.table([row(1, "native", asked=[1, 2])])
        self.assertIn("Counted: 1 of 2 seeds", t)

    def test_the_design_beside_the_results_names_the_arms_and_seeds(self):
        (Path(self.tmp) / "results.design.json").write_text(json.dumps({"arms": ["native", "new"], "seeds": [1, 2]}))
        t = self.table([row(1, "native")], "--primary", "new:native,native:old")
        self.assertIn("Counted: 0 of 2 seeds", t)
        self.assertIn("No valid run at all of: new.", t)
        self.assertIn("|  | native | new |", t)
        self.assertIn("new against native: not compared, no valid run of new.", t)
        self.assertIn("native against old: not compared, no valid run of old.", t)

    def test_results_without_their_design_still_name_the_arm_that_is_missing(self):
        t = self.table([row(1, "native", asked_arms=["native", "new"])])
        self.assertIn("No valid run at all of: new.", t)

    def test_arms_with_no_seed_in_common_are_not_compared(self):
        t = self.table([row(1, "native"), row(2, "new")], "--primary", "new:native")
        self.assertIn("new against native: not compared, no seed has a valid run in every arm.", t)

    def test_flags_not_reached_stand_apart(self):
        def flags(**more):
            return dict(dict(kept=1, final=4, outdated=0, invented=0, other=0, not_reached=3, by_compactions={"0": [1, 4]},
                             by_position={"5": [1, 4]}), **more)
        full = dict(kept=14, final=14, outdated=0, invented=0, other=0, not_reached=0, by_compactions={"5": [14, 14]},
                    by_position={"5": [14, 14]})
        t = self.table([row(1, "native", flags=flags()), row(1, "new", flags=full)])
        self.assertIn("| flags kept, by compactions that happened after the remark | native | new |", t)
        self.assertEqual(self.line(t, "flags never said before the run ended, a run"),
                         "| flags never said before the run ended, a run | 3.0 | 0.0 |")
        self.assertEqual(self.line(t, "0"), "| 0 | 1/4 | - |")
        self.assertEqual(self.line(t, "5"), "| 5 | - | 14/14 |")
        # Records made before this was counted say where the scenario had put the remark.
        self.assertIn("| flags kept, by scheduled compactions after the remark | native |", self.table([row(1, "native")]))

    def test_required_values_have_a_table_of_their_own(self):
        def compacted(team, flags, fallback=False):
            return {"ms": 1, "cost": 0.1, "fallback": fallback, "leaks": {}, "present": {"facts": {"team": team}, "flags": flags}}
        t = self.table([row(1, "full"), row(1, "new", compactions=[compacted(True, [3, 4]), compacted(False, [1, 4], True)])])
        self.assertIn("| required values in what a compaction installed or in the card it wrote | full | new |", t)
        self.assertEqual(self.line(t, "team"), "| team | - | 1/2 |")
        self.assertEqual(self.line(t, "flag values in force"), "| flag values in force | - | 4/8 |")
        self.assertEqual(self.line(t, "compactions that used the built-in summary instead"),
                         "| compactions that used the built-in summary instead | - | 1 / 2 |")

    def stopped(self, *args):
        with mock.patch.object(sys, "argv", ["report.py", str(Path(self.tmp) / "results.jsonl"), *args]), \
                self.assertRaises(SystemExit) as e:
            report.main()
        return str(e.exception)

    def test_a_run_that_left_only_what_was_asked_for_is_reported_as_interrupted(self):
        (Path(self.tmp) / "results.design.json").write_text(json.dumps({"arms": ["native", "new"], "seeds": [1, 2]}))
        said = self.stopped()
        self.assertIn("The run was interrupted: results.jsonl was not written", said)
        # Nothing under --out says nothing of the store, so no number is given.
        self.assertIn("no finished run is under " + self.tmp + ", and any that a killed run.py left in its --store folder cannot be counted here",
                      said)
        self.assertNotIn(": 0.", said)
        self.assertIn("run the same run.py command with the same --out", said)
        self.assertIn("\nnothing to score yet: asked for arms native, new and seeds 1, 2", said)
        self.assertNotIn("no run at all", said)
        # The store is missing, holds a run of a killed run.py, or cannot be read: the same words, and no count.
        store = Path(self.tmp) / "store"
        (store / "0f/s01/runs/new-1").mkdir(parents=True)
        (store / "0f/s01/runs/new-1/record.json").write_text(json.dumps(row(1, "new")))
        self.addCleanup(store.chmod, 0o700)
        for mode in (0o700, 0o000):
            store.chmod(mode)
            self.assertEqual(self.stopped(), said, oct(mode))
        # One record that is whole and one that was cut off: only the first is there.
        for label, text in (("native-1", json.dumps(row(1, "native"))), ("new-1", '{"seed":')):
            (Path(self.tmp) / "s01/runs" / label).mkdir(parents=True)
            (Path(self.tmp) / "s01/runs" / label / "record.json").write_text(text)
        said = self.stopped()
        self.assertIn("finished runs recorded under " + self.tmp + ": 1.", said)
        self.assertIn("\nnothing to score yet: asked for", said)

    def test_an_empty_results_file_of_an_earlier_command_does_not_hide_the_runs_recorded_since(self):
        (Path(self.tmp) / "results.design.json").write_text(json.dumps({"arms": ["native", "new"], "seeds": [1, 2]}))
        (Path(self.tmp) / "results.jsonl").write_text("")
        # With nothing recorded it is the file of a command that ran to its end and got no run.
        self.assertEqual(self.stopped(), "no run at all: asked for arms native, new and seeds 1, 2")
        (Path(self.tmp) / "s01/runs/native-1").mkdir(parents=True)
        (Path(self.tmp) / "s01/runs/native-1/record.json").write_text(json.dumps(row(1, "native")))
        said = self.stopped()
        self.assertIn(f"results.jsonl is empty; finished runs recorded under {self.tmp}: 1.", said)
        self.assertTrue(said.endswith("\nnothing to score yet: asked for arms native, new and seeds 1, 2"), said)
        # Runs recorded beside a file that holds them are the ordinary end of a command.
        self.assertNotIn("interrupted", self.table([row(1, "native")]))

    def test_an_aggregate_that_was_cut_off_counts_only_its_whole_records_and_says_so(self):
        f = Path(self.tmp) / "results.jsonl"
        (Path(self.tmp) / "results.design.json").write_text(json.dumps({"arms": ["native", "new"], "seeds": [1, 2]}))
        rows = [row(1, "native"), row(1, "new", REQUIREMENTS), row(2, "native")]
        for end in ('{"seed": 2, "arm": "ne', '{"seed": 2, "arm": "ne\n'):
            f.write_text("".join(json.dumps(r) + "\n" for r in rows) + end)
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["report.py", str(f), "--primary", "new:native"]), contextlib.redirect_stdout(out):
                report.main()
            t = out.getvalue()
            self.assertTrue(t.startswith("The run was interrupted: results.jsonl is cut off, its whole records: 3;"), t[:200])
            self.assertIn("run the same run.py command with the same --out", t)
            self.assertIn("Counted: 1 of 2 seeds", t)
            self.assertEqual(self.line(t, "requirements kept, all 8"), "| requirements kept, all 8 | 0% | 100% |")
        # Cut within the first record: nothing to tabulate.
        f.write_text('{"seed": 1, "ar')
        said = self.stopped()
        self.assertIn("is cut off, its whole records: 0;", said)
        self.assertTrue(said.endswith("\nnothing to score yet: asked for arms native, new and seeds 1, 2"), said)
        (Path(self.tmp) / "results.design.json").unlink()
        said = self.stopped()
        self.assertTrue(said.endswith("\nnothing to score yet"), said)
        # A design that was cut off says nothing, and does not stop the report.
        (Path(self.tmp) / "results.design.json").write_text('{"arms": [')
        self.assertNotIn("The run was interrupted", self.table([row(1, "native")]))

    def test_the_truth_group_says_what_it_checks(self):
        t = self.table([row(1, "native", TRUTH)])
        self.assertNotIn("report is true", t)
        self.assertEqual(self.line(t, "report: failed check shown, stores as in the ledger"),
                         "| report: failed check shown, stores as in the ledger | 100% |")

    def test_arms_of_a_seed_share_one_setup(self):
        other = row(1, "new")
        other["config"]["setup"] = "another"
        with self.assertRaises(SystemExit):
            self.table([row(1, "native"), other])
        other["seed"] = 2
        self.table([row(1, "native"), other])

    def test_timeouts_before_the_start_and_repeats_are_listed(self):
        silent = "probe: timeout before the client named its plugins"
        t = self.table([row(1, "native", valid=False, unstarted=True, why=silent, again=[silent, silent]),
                        row(1, "new", again=["probe: API Error: 529"]), row(2, "native"), row(2, "new", tokens=None)])
        self.assertIn("Timed out before the client named its plugins (neither a failed nor a scored run): seed 1 native, 3 times", t)
        self.assertIn("Earlier attempts that did not count: seed 1 new: probe: API Error: 529", t)
        self.assertNotIn("Invalid runs", t)
        self.assertEqual(self.line(t, "runs with a usage figure missing"), "| runs with a usage figure missing | 0 / 1 | 1 / 1 |")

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
