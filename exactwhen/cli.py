"""Command-line interface. Exit codes: 0 ok, 2 bad input, 3 no occurrence,
4 verify mismatch."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from .engine import NoOccurrence, occurrences
from .oracle import OracleTooLarge, oracle_occurrences
from .parser import MAX_YEAR, MIN_YEAR, ParseError, parse

UTC = timezone.utc


def _parse_after(text: str, sched) -> datetime:
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00")
                                    .replace("z", "+00:00"))
    except ValueError:
        raise ParseError(
            f"--after '{text}' is not an ISO datetime", 0,
            "write e.g. --after 2026-12-19T00:00:00+08:00; a naive "
            "datetime is read in the schedule's zone")
    if not MIN_YEAR <= dt.year <= MAX_YEAR:
        raise ParseError(f"--after year must be between {MIN_YEAR} and "
                         f"{MAX_YEAR}", 0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=sched.tz)
    return dt


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="exactwhen",
        description="Next occurrences of a human schedule expression, "
                    "exact across DST, leap years and short months.")
    p.add_argument("expression", help="e.g. 'every weekday at 09:00 "
                                      "Asia/Makassar'")
    p.add_argument("-n", type=int, default=5,
                   help="how many occurrences (1-1000, default 5)")
    p.add_argument("--after", default=None,
                   help="ISO datetime to start after (default: now); "
                        "naive values are read in the schedule zone")
    p.add_argument("--inclusive", action="store_true",
                   help="include an occurrence exactly at --after")
    p.add_argument("--json", action="store_true",
                   help="machine-readable output")
    p.add_argument("--no-why", action="store_true",
                   help="hide the per-occurrence why-trace")
    p.add_argument("--verify", action="store_true",
                   help="also check the engine against the brute-force "
                        "minute-scanning oracle")
    p.add_argument("--verify-days", type=int, default=370,
                   help="oracle window in days (default 370, max 4000)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if not 1 <= args.n <= 1000:
        print("error: -n must be between 1 and 1000", file=sys.stderr)
        return 2
    if not 1 <= args.verify_days <= 4000:
        print("error: --verify-days must be between 1 and 4000",
              file=sys.stderr)
        return 2
    try:
        sched = parse(args.expression)
        after = _parse_after(args.after, sched) if args.after \
            else datetime.now(UTC)
    except ParseError as exc:
        print(exc.render(args.expression), file=sys.stderr)
        return 2

    try:
        result = occurrences(sched, after, n=args.n,
                             inclusive=args.inclusive)
    except NoOccurrence as exc:
        print(f"no occurrence: {exc}", file=sys.stderr)
        return 3

    verify = None
    if args.verify:
        end = after + timedelta(days=args.verify_days)
        try:
            oracle = oracle_occurrences(sched, after, end,
                                        inclusive=args.inclusive)
            engine = occurrences(sched, after, n=100_000,
                                 inclusive=args.inclusive,
                                 end=end,
                                 raise_if_empty=False).occurrences
        except (OracleTooLarge, NoOccurrence) as exc:
            print(f"verify: cannot run: {exc}", file=sys.stderr)
            return 2
        engine_utc = [o.utc for o in engine]
        oracle_utc = [o.astimezone(UTC) for o in oracle]
        verify = {
            "window_days": args.verify_days,
            "engine": len(engine_utc),
            "oracle": len(oracle_utc),
            "match": engine_utc == oracle_utc,
        }
        if not verify["match"]:
            only_engine = sorted(set(engine_utc) - set(oracle_utc))
            only_oracle = sorted(set(oracle_utc) - set(engine_utc))
            verify["only_engine"] = [d.isoformat() for d in only_engine[:5]]
            verify["only_oracle"] = [d.isoformat() for d in only_oracle[:5]]

    if args.json:
        payload = {
            "expression": args.expression,
            "interpreted_as": sched.describe(),
            "after": after.isoformat(),
            "occurrences": [
                {"local": o.iso(), "utc": o.utc.isoformat(),
                 "why": o.why} for o in result.occurrences],
            "notes": result.notes,
            "sequence_ended": result.ended,
        }
        if verify is not None:
            payload["verify"] = verify
        print(json.dumps(payload, indent=2))
    else:
        print(f"schedule: {sched.describe()}")
        print(f"after:    {after.isoformat()}")
        for occ in result.occurrences:
            print(f"{occ.iso()}  ({occ.utc.isoformat()} UTC)")
            if not args.no_why:
                print(f"  why: {occ.why}")
        for note in result.notes:
            print(f"note: {note}")
        if result.ended:
            print("note: sequence ended (count/until exhausted); "
                  "fewer occurrences than requested")
        if verify is not None:
            status = "PASS" if verify["match"] else "MISMATCH"
            print(f"verify: {status} - engine and brute-force oracle "
                  f"agree on {verify['oracle']} occurrence(s) over "
                  f"{verify['window_days']} days"
                  if verify["match"] else
                  f"verify: MISMATCH - engine {verify['engine']} vs "
                  f"oracle {verify['oracle']}; only engine: "
                  f"{verify.get('only_engine')}; only oracle: "
                  f"{verify.get('only_oracle')}")
    if verify is not None and not verify["match"]:
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
