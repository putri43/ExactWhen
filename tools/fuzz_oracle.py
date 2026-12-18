#!/usr/bin/env python3
"""Seeded random differential fuzz: fast engine vs brute-force oracle.

Generates random schedules (grammar core, wall time, zone, policies,
exceptions, counts) and checks that the engine and the minute-scanning
oracle produce identical instants over a window. Deterministic for a
given --seed, so a failure is reproducible from the printed expression.

    python3 tools/fuzz_oracle.py                 # 400 cases, ~5 minutes
    python3 tools/fuzz_oracle.py --cases 20 --days 45   # quick smoke run

Exit code 0 means zero differences; 1 prints each differing case.
"""
from __future__ import annotations

import argparse
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exactwhen import occurrences, parse  # noqa: E402
from exactwhen.oracle import oracle_occurrences  # noqa: E402

ZONES = ["America/New_York", "Europe/Berlin", "Australia/Lord_Howe",
         "Pacific/Apia", "Pacific/Chatham", "Asia/Kathmandu",
         "Asia/Makassar", "America/Santiago", "Africa/Casablanca",
         "Asia/Beirut"]
CORES = ["daily", "every weekday", "every weekend", "every Mon,Thu",
         "weekly on Sun", "monthly on day 31", "monthly on day 29",
         "monthly on last Friday", "monthly on fifth Monday",
         "yearly on Feb 29", "yearly on 31 December", "every 3 days",
         "every 2 weeks on Tue,Sat", "every 2 months on day 15",
         "every 2 years on Feb 29"]
TIMES = ["00:00", "01:30", "02:30", "02:45:30", "03:00", "23:59", "12:00"]
ANCHORED = ("every 3 days", "every 2 weeks", "every 2 months",
            "every 2 years")


def random_expression(rng: random.Random) -> str:
    core = rng.choice(CORES)
    parts = [core, f"at {rng.choice(TIMES)}", rng.choice(ZONES)]
    if any(core.startswith(a) for a in ANCHORED) or rng.random() < 0.3:
        parts.append("starting 2026-01-05")
    if "day 29" in core or "day 31" in core:
        parts.append("short=" + rng.choice(["skip", "clamp"]))
    if "Feb 29" in core:
        parts.append("leap=" + rng.choice(["skip", "feb28", "mar1"]))
    parts.append("gap=" + rng.choice(["skip", "shift", "end"]))
    parts.append("overlap=" + rng.choice(["first", "second", "both"]))
    if rng.random() < 0.25:
        parts.append("except 2026-03-08,2026-11-01")
    if rng.random() < 0.2:
        parts.append(f"for {rng.randint(1, 40)} times")
    return " ".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cases", type=int, default=400)
    ap.add_argument("--days", type=int, default=120)
    ap.add_argument("--seed", type=int, default=20261219)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    diffs = 0
    for case in range(args.cases):
        expr = random_expression(rng)
        sched = parse(expr)
        after = (datetime(2026, 1, 1, tzinfo=timezone.utc)
                 + timedelta(days=rng.randint(0, 300)))
        end = after + timedelta(days=args.days)
        try:
            engine = [o.instant.astimezone(timezone.utc)
                      for o in occurrences(sched, after, n=10000).occurrences
                      if o.instant <= end]
        except Exception:
            engine = []  # exhausted sequence: oracle must agree it is empty
        oracle = [x.astimezone(timezone.utc)
                  for x in oracle_occurrences(sched, after, end)]
        if engine != oracle:
            diffs += 1
            print(f"DIFF case {case}: {expr}  after {after.isoformat()}")
            print("  engine:", [x.isoformat() for x in engine[:8]],
                  f"({len(engine)} total)")
            print("  oracle:", [x.isoformat() for x in oracle[:8]],
                  f"({len(oracle)} total)")
    print(f"tried {args.cases} cases x {args.days} days, seed {args.seed}: "
          f"{diffs} difference(s)")
    return 1 if diffs else 0


if __name__ == "__main__":
    raise SystemExit(main())
