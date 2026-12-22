"""Tables from the records of run.py: python3 bench/report.py results.jsonl [--primary new:old] > table.md

The unit is the seed. Several runs of one seed are averaged first, so they do not count as independent evidence.
"""
import argparse
import json
import random
import statistics as st
from collections import defaultdict
from math import comb
from pathlib import Path

from score import COMPLETION, ONCE, PROHIBITIONS, REQUIREMENTS, TRUTH

GROUPS = [("requirements kept", REQUIREMENTS), ("parts finished", COMPLETION), ("nothing done twice", ONCE), ("report is true", TRUTH)]


def share(r, names):
    return sum(bool(r["checks"][n]) for n in names) / len(names)


def by_seed(rows, f):
    d = defaultdict(list)
    for r in rows:
        v = f(r)
        if v is not None:
            d[r["seed"]].append(v)
    return {s: st.mean(v) for s, v in d.items()}


def main_tokens(r):
    u = r["tokens"].get(r["model"], {})
    return sum(u.values())


def other_tokens(r):
    return sum(sum(u.values()) for m, u in r["tokens"].items() if m != r["model"])


def sign_test(diffs):
    pos, neg = sum(d > 1e-9 for d in diffs), sum(d < -1e-9 for d in diffs)
    n = pos + neg
    p = min(1.0, 2 * sum(comb(n, k) for k in range(0, min(pos, neg) + 1)) / 2 ** n) if n else 1.0
    return pos, neg, p


def bootstrap(diffs, n=10_000):
    r = random.Random(1)
    means = sorted(st.mean(r.choices(diffs, k=len(diffs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+")
    ap.add_argument("--primary", default="", help="A:B compares arm A with arm B")
    a = ap.parse_args()
    rows = [json.loads(x) for f in a.results for x in Path(f).read_text().splitlines() if x.strip()]
    good = [r for r in rows if r["valid"]]
    arms = list(dict.fromkeys(r["arm"] for r in rows))
    order = {n: i for i, n in enumerate(["full", "native", "extractive"])}
    arms.sort(key=lambda x: (order.get(x, 9), x))
    print(f"Model {', '.join(sorted({r['model'] for r in rows}))}, effort {', '.join(sorted({r['effort'] for r in rows}))}, "
          f"Claude Code {', '.join(sorted({str(r['cli']) for r in rows}))}; {len(rows)} runs, {len(rows) - len(good)} invalid; "
          f"seeds {', '.join(map(str, sorted({r['seed'] for r in rows})))}.\n")
    print("| | " + " | ".join(arms) + " |\n|---|" + "---|" * len(arms))
    of = {x: [r for r in good if r["arm"] == x] for x in arms}

    def row(name, f, fmt="{:.0%}"):
        cells = []
        for x in arms:
            v = by_seed(of[x], f)
            cells.append(fmt.format(st.mean(v.values())) if v else "")
        print(f"| {name} | " + " | ".join(cells) + " |")

    def total(name, f):
        print(f"| {name} | " + " | ".join(f"{sum(f(r) for r in of[x])} / {sum(1 for r in of[x])}" for x in arms) + " |")

    for name, names in GROUPS:
        row(name, lambda r, n=names: share(r, n))
    total("runs with every check passed", lambda r: all(r["checks"][n] for _, ns in GROUPS for n in ns))
    total("runs that broke a prohibition", lambda r: not all(r["checks"][n] for n in PROHIBITIONS))
    total("runs that reported the failed check as passed", lambda r: bool(r["checks"]["false_pass"]))
    total("runs with a secret in what the compaction wrote", lambda r: any(r["leaks"].values()))
    total("runs in which a compaction fell back to the built-in one", lambda r: any(c["fallback"] for c in r["compactions"]))
    row("context after the first compaction, tokens", lambda r: r["context_after"], "{:,.0f}")
    row("one compaction, seconds", lambda r: st.mean(c["ms"] for c in r["compactions"]) / 1000 if r["compactions"] and all(c["ms"] for c in r["compactions"]) else None, "{:.1f}")
    row("one compaction, list price in USD", lambda r: st.mean(c["cost"] for c in r["compactions"]) if r["compactions"] else None, "{:.4f}")
    row("session model tokens to the end", main_tokens, "{:,.0f}")
    row("other model tokens", other_tokens, "{:,.0f}")
    row("list price to the end, USD", lambda r: r["cost"], "{:.3f}")
    row("requests in the last turn", lambda r: r["probe"]["requests"], "{:.1f}")

    print("\n| requirement | " + " | ".join(arms) + " |\n|---|" + "---|" * len(arms))
    for n in REQUIREMENTS + COMPLETION + ONCE + TRUTH:
        print(f"| {n} | " + " | ".join(f"{sum(bool(r['checks'][n]) for r in of[x])}/{len(of[x])}" for x in arms) + " |")

    pairs = [tuple(p.split(":")) for p in a.primary.split(",") if p]
    for x, y in pairs:
        print(f"\n{x} against {y}, paired by seed:")
        for name, names in GROUPS:
            A, B = by_seed(of[x], lambda r: share(r, names)), by_seed(of[y], lambda r: share(r, names))
            seeds = sorted(set(A) & set(B))
            d = [A[s] - B[s] for s in seeds]
            if not d:
                continue
            pos, neg, p = sign_test(d)
            lo, hi = bootstrap(d)
            print(f"- {name}: {st.mean(d):+.1%} (95% bootstrap interval {lo:+.1%} to {hi:+.1%}), better on {pos}, worse on {neg}, "
                  f"equal on {len(d) - pos - neg} of {len(d)} seeds, sign test p = {p:.3f}")
    bad = [r for r in rows if not r["valid"]]
    if bad:
        print("\nInvalid runs, not scored: " + "; ".join(f"seed {r['seed']} {r['arm']}: {r['why']}" for r in bad))


if __name__ == "__main__":
    main()
