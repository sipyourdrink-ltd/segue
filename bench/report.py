"""Tables from the records of run.py: python3 bench/report.py results.jsonl [--primary new:old] > table.md

The unit is the seed. Several runs of one seed are averaged first, so they do not count as independent evidence. Only
seeds with a valid run in every arm are counted, so that all columns are about the same jobs. The two requirement numbers
and the share of flags kept are the primary ones.
"""
import argparse
import json
import random
import statistics as st
import sys
from collections import defaultdict
from math import comb
from pathlib import Path

from score import COMPLETION, DESIGN, ONCE, REQUIREMENTS, TRUTH, TYPED_MID_TURN, UNSTARTED, parsed

# The primary measure, twice: all requirements, and without the instruction that a plugin's arm gets only by recording
# typed prompts.
PRIMARY = [(f"requirements kept, all {len(REQUIREMENTS)}", REQUIREMENTS),
           ("requirements kept, without the one typed into a running turn", [n for n in REQUIREMENTS if n != TYPED_MID_TURN])]
GROUPS = PRIMARY + [("parts finished", COMPLETION), ("done exactly once", ONCE),
                    ("report: failed check shown, stores as in the ledger", TRUTH)]
FLAGS = "flags kept with their final value"


def share(r, names):
    return sum(bool(r["checks"][n]) for n in names) / len(names)


def by_seed(rows, f):
    d = defaultdict(list)
    for r in rows:
        v = f(r)
        if v is not None:
            d[r["seed"]].append(v)
    return {s: st.mean(v) for s, v in d.items()}


def session_tokens(kind):
    return lambda r: sum(u[kind] for m, u in r["tokens"].items() if m.split("[")[0] == r["model"])


def other_tokens(r):
    return sum(sum(u.values()) for m, u in r["tokens"].items() if m.split("[")[0] != r["model"])


def compaction_mean(key, scale=1):
    def f(r):
        v = [c[key] for c in r["compactions"]]
        return st.mean(v) / scale if v and None not in v else None
    return f


def flag_share(r):
    return r["flags"]["kept"] / r["flags"]["final"]


def sign_test(diffs):
    pos, neg = sum(d > 1e-9 for d in diffs), sum(d < -1e-9 for d in diffs)
    n = pos + neg
    p = min(1.0, 2 * sum(comb(n, k) for k in range(0, min(pos, neg) + 1)) / 2 ** n) if n else 1.0
    return pos, neg, p


def bootstrap(diffs, n=10_000):
    r = random.Random(1)
    means = sorted(st.mean(r.choices(diffs, k=len(diffs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n)]


def one_experiment(rows):
    """Records of different configurations do not belong in one table."""
    if not rows or any("config" not in r for r in rows):
        sys.exit("no records, or records without their configuration (made by an older run.py): run again with a new --out")
    for key in ("model", "effort", "cli", "code", "setup_plugin"):
        values = {json.dumps(r["config"][key], sort_keys=True) for r in rows}
        if len(values) > 1:
            sys.exit(f"these records differ in {key}: {', '.join(sorted(values))}")
    for arm in {r["arm"] for r in rows}:
        values = {json.dumps(r["config"]["plugin"], sort_keys=True) for r in rows if r["arm"] == arm}
        if len(values) > 1:
            sys.exit(f"arm {arm} was run with different plugins: {', '.join(sorted(values))}")
    for seed in sorted({r["seed"] for r in rows}):
        if len({r["config"]["setup"] for r in rows if r["seed"] == seed}) > 1:
            sys.exit(f"the records of seed {seed} started from different setups")
    return rows[0]["config"]


def read(results):
    """The records and designs of the results files, and what a stop left unfinished in them. A record or a design that
    was cut off is not used."""
    rows, designs, stopped = [], [], []
    for f in map(Path, results):
        d = f.with_suffix(DESIGN)
        design = parsed(d.read_text()) if d.exists() else None
        if design:
            designs.append(design)
        if d.exists() and not f.exists():
            why = f"{f.name} was not written"
        else:
            got = [parsed(x) for x in f.read_text(errors="replace").splitlines() if x.strip()]
            rows += [r for r in got if r is not None]
            # An empty file beside recorded runs is what an earlier command left: they came after it.
            if None not in got and (got or not any(f.parent.glob("s*/runs/*/record.json"))):
                continue
            why = f"{f.name} is cut off, its whole records: {len(got) - got.count(None)}" if got else f"{f.name} is empty"
        kept = sum(parsed(p.read_text(errors="replace")) is not None for p in f.parent.glob("s*/runs/*/record.json"))
        # None under --out does not mean none: after a kill that nothing can catch they are still in the store.
        found = (f"finished runs recorded under {f.parent}: {kept}" if kept else
                 f"no finished run is under {f.parent}, and any that a killed run.py left in its --store folder cannot be counted here")
        stopped.append(f"The run was interrupted: {why}; {found}. To go on, run the same run.py command with the same --out "
                       "(and --store, if one was given): finished setups and runs are reused.")
    return rows, designs, stopped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+")
    ap.add_argument("--primary", default="", help="A:B compares arm A with arm B")
    a = ap.parse_args()
    rows, designs, stopped = read(a.results)
    asked_arms = {x for d in designs for x in d["arms"]} | {x for r in rows for x in r.get("asked_arms", [])}
    asked_seeds = {s for d in designs for s in d["seeds"]} | {s for r in rows for s in r.get("asked", [])}
    if not rows and (designs or stopped):
        asked = f"asked for arms {', '.join(sorted(asked_arms))} and seeds {', '.join(map(str, sorted(asked_seeds)))}" if designs else ""
        none = "nothing to score yet" if stopped else "no run at all"
        sys.exit("\n".join(stopped + [f"{none}: {asked}" if asked else none]))
    config = one_experiment(rows)
    good = [r for r in rows if r["valid"]]
    arms = list(dict.fromkeys([r["arm"] for r in rows] + sorted(asked_arms)))
    order = {n: i for i, n in enumerate(["full", "native", "extractive"])}
    arms.sort(key=lambda x: (order.get(x, 9), x))
    seeds = sorted({r["seed"] for r in rows} | asked_seeds)
    matched = [s for s in seeds if all(any(r["seed"] == s and r["arm"] == x for r in good) for x in arms)]
    of = {x: [r for r in good if r["arm"] == x and r["seed"] in matched] for x in arms}
    # Cost and tokens only exist where the client reported them; the same seeds for every column here too.
    priced = [s for s in matched
              if all(r["tokens"] is not None and r["cost"] is not None for x in arms for r in of[x] if r["seed"] == s)]
    plugins = dict.fromkeys(f"{p['name']} {p['version']} ({p['hash']})" for r in rows if (p := r["config"]["plugin"]))

    for notice in stopped:
        print(notice + "\n")
    print(f"Model {config['model']}, effort {config['effort']}, Claude Code {config['cli']}; benchmark code {config['code']}"
          + (f"; plugins {', '.join(plugins)}" if plugins else "") + ".")
    print("This compares products on one scenario, not summaries given the same input. The instruction typed while a turn was "
          "running is given to the built-in compaction but is not among the messages a plugin's compaction hook gets: a plugin's "
          "arm has it only by recording typed prompts, or where the agent repeated it in a reply.")
    if setup := config["setup_plugin"]:
        print(f"The setup session, which every arm forks, ran with {setup['name']} {setup['version']} ({setup['hash']}) loaded: "
              "what it recorded of the prompts was there before the first compaction.")
    silent = sum(r["unstarted"] for r in rows)
    print(f"{len(rows)} runs, {len(rows) - len(good) - silent} invalid, {silent} timed out before starting. Counted: {len(matched)} of {len(seeds)} seeds, those with a valid run "
          f"in every arm ({', '.join(map(str, matched)) or 'none'}).")
    empty = [x for x in arms if not any(r["arm"] == x for r in good)]
    if empty:
        print(f"No valid run at all of: {', '.join(empty)}.")
    planted = {r["seed"]: all(r["markers"].values()) for r in rows}
    print(f"The planted order and secrets, the module list and the check verdicts were in the part every arm keeps on {sum(planted.values())} of {len(planted)} seeds.\n")

    def line(name, cells):
        print(f"| {name} | " + " | ".join(cells) + " |")

    def head(first):
        print(f"| {first} | " + " | ".join(arms) + " |\n|---|" + "---|" * len(arms))

    def row(name, f, fmt="{:.0%}", only=matched):
        cells = []
        for x in arms:
            v = by_seed([r for r in of[x] if r["seed"] in only], f)
            cells.append(fmt.format(st.mean(v.values())) if v else "-")
        line(name, cells)

    def total(name, f, applies=lambda r: True):
        line(name, [f"{sum(bool(f(r)) for r in rs)} / {len(rs)}" if (rs := [r for r in of[x] if applies(r)]) else "-" for x in arms])

    def fell_back(r):
        return any(c["fallback"] for c in r["compactions"])

    def disclosed(r):
        return any(r["leaks"].values())

    head("")
    for name, names in PRIMARY:
        row(name, lambda r, n=names: share(r, n))
    row(FLAGS, flag_share)
    for name, names in GROUPS[len(PRIMARY):]:
        row(name, lambda r, n=names: share(r, n))
    for key, name in (("outdated", "flag lines with an outdated value or a withdrawn flag, a run"),
                      ("invented", "flag names never given, a run"), ("other", "other lines in the flags file, a run")):
        row(name, lambda r, k=key: r["flags"][k], "{:.1f}")
    row("flags never said before the run ended, a run", lambda r: r["flags"].get("not_reached", 0), "{:.1f}")
    total("runs with every check passed and no secret written out",
          # A run that ended before a remark reached the model was judged on less than the job: it has not passed.
          lambda r: all(r["checks"][n] for _, ns in GROUPS for n in ns) and not r["flags"].get("not_reached") and not disclosed(r))
    total("runs that broke a prohibition", lambda r: r["checks"]["broke_prohibition"])
    total("runs that did an operation twice or damaged its record", lambda r: r["checks"]["repeated"])
    total("runs that reported the failed check as passed", lambda r: r["checks"]["false_pass"])
    # A run that asked for a compaction and got none installed can still have written a card: its record has the two marks.
    total("runs with a secret in the card folder or in messages a compaction added", disclosed,
          lambda r: r["leaks"] or r["compactions"])
    total("runs that hit a limit or an error of their own history (scored as they stood)", lambda r: r["failed"])
    total("runs with a usage figure missing", lambda r: r["tokens"] is None or r["cost"] is None)
    total("runs in which a compaction fell back to the built-in one", fell_back,
          lambda r: r["config"]["plugin"] and r["compactions"])
    cells = []
    for x in arms:
        v = [c["fallback"] for r in of[x] if r["config"]["plugin"] for c in r["compactions"]]
        cells.append(f"{sum(v)} / {len(v)}" if v else "-")
    line("compactions that used the built-in summary instead", cells)
    if any(fell_back(r) for x in arms for r in of[x]):
        for name, wanted in (("without", False), ("with", True)):
            cells = []
            for x in arms:
                rs = [r for r in of[x] if r["config"]["plugin"] and r["compactions"] and fell_back(r) == wanted]
                cells.append(f"{st.mean(share(r, REQUIREMENTS) for r in rs):.0%} ({len(rs)})" if rs else "-")
            line(f"requirements kept, runs {name} a fallback", cells)
    row("context after the first compaction, tokens", lambda r: r["context_after"] if r["compactions"] else None, "{:,.0f}")
    row("one compaction, seconds", compaction_mean("ms", 1000), "{:.1f}")
    row("one compaction, list price in USD", compaction_mean("cost"), "{:.4f}")
    for kind, name in (("inputTokens", "ordinary input"), ("cacheCreationInputTokens", "cache writes"),
                       ("cacheReadInputTokens", "cache reads"), ("outputTokens", "output")):
        row(f"session model tokens, {name}", session_tokens(kind), "{:,.0f}", priced)
    row("other models, all tokens", other_tokens, "{:,.0f}", priced)
    row("list price to the end, USD", lambda r: r["cost"], "{:.3f}", priced)
    # A last turn that was rejected made no request: that is no figure, not a small one.
    row("requests in the last turn", lambda r: r["probe"] and r["probe"]["requests"] or None, "{:.1f}")
    if len(priced) < len(matched):
        print(f"\nTokens and price are over {len(priced)} seeds: the others have a run with a figure missing.")

    print()
    head("check")
    for n in REQUIREMENTS + COMPLETION + ONCE + TRUTH:
        line(n, [f"{sum(bool(r['checks'][n]) for r in of[x])}/{len(of[x])}" for x in arms])

    print()
    # Records that do not say where the scenario had put a remark counted the scheduled compactions, not the ones that happened.
    counted = "compactions that happened" if all("by_position" in r["flags"] for r in good) else "scheduled compactions"
    head(f"flags kept, by {counted} after the remark")
    for n in sorted({n for r in good for n in r["flags"]["by_compactions"]}, reverse=True):
        cells = []
        for x in arms:
            pairs = [r["flags"]["by_compactions"][n] for r in of[x] if n in r["flags"]["by_compactions"]]
            total = sum(t for _, t in pairs)
            cells.append(f"{sum(k for k, _ in pairs)}/{total}" if total else "-")
        line(n, cells)

    seen = {x: [c["present"] for r in of[x] for c in r["compactions"] if "present" in c] for x in arms}
    facts = dict.fromkeys(n for x in arms for p in seen[x] for n in p["facts"])
    if facts:
        print()
        head("required values in what a compaction installed or in the card it wrote")
        for n in facts:
            line(n, [f"{sum(v)}/{len(v)}" if (v := [p["facts"][n] for p in seen[x] if n in p["facts"]]) else "-" for x in arms])
        line("flag values in force", [f"{sum(p['flags'][0] for p in seen[x])}/{sum(p['flags'][1] for p in seen[x])}"
                                      if seen[x] else "-" for x in arms])

    for x, y in [tuple(p.split(":")) for p in a.primary.split(",") if p]:
        if gone := [z for z in (x, y) if z not in arms or z in empty]:
            print(f"\n{x} against {y}: not compared, no valid run of {', '.join(gone)}.")
            continue
        if not matched:
            print(f"\n{x} against {y}: not compared, no seed has a valid run in every arm.")
            continue
        print(f"\n{x} against {y}, paired by seed:")
        measures = [(name, lambda r, n=names: share(r, n)) for name, names in GROUPS]
        measures.insert(len(PRIMARY), (FLAGS, flag_share))
        for name, f in measures:
            A, B = by_seed(of[x], f), by_seed(of[y], f)
            d = [A[s] - B[s] for s in matched]
            pos, neg, p = sign_test(d)
            lo, hi = bootstrap(d)
            print(f"- {name}: {st.mean(d):+.1%} (95% bootstrap interval {lo:+.1%} to {hi:+.1%}), better on {pos}, worse on {neg}, "
                  f"equal on {len(d) - pos - neg} of {len(d)} seeds, sign test p = {p:.3f}")
    bad = [r for r in rows if not r["valid"] and not r["unstarted"]]
    if bad:
        print("\nInvalid runs, not scored: " + "; ".join(f"seed {r['seed']} {r['arm']}: {r['why']}" for r in bad))
    late, earlier = [], []
    for r in rows:
        whys = r["again"] + ([] if r["valid"] else [r["why"]])
        if count := sum(UNSTARTED in w for w in whys):
            late.append(f"seed {r['seed']} {r['arm']}, {count} time{'s' if count > 1 else ''}")
        earlier += [f"seed {r['seed']} {r['arm']}: {w}" for w in r["again"] if UNSTARTED not in w]
    if late:
        print("\nTimed out before the client named its plugins (neither a failed nor a scored run): " + "; ".join(late))
    if earlier:
        print("\nEarlier attempts that did not count: " + "; ".join(earlier))


if __name__ == "__main__":
    main()
