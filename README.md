# ExactWhen

**Code Olympics Winter Championship 2026 — Precision lane.**

Human schedule expressions in, exact occurrence instants out — correct
across DST gaps and overlaps, leap years, short months, and even a whole
skipped calendar day. Python standard library only (`zoneinfo`), zero
dependencies.

```
$ python3 -m exactwhen "daily at 02:30 America/New_York gap=shift" \
    --after 2026-03-07T00:00:00-05:00 -n 3 --verify --verify-days 10
schedule: every day at 02:30 America/New_York, gap=shift overlap=first
after:    2026-03-07T00:00:00-05:00
2026-03-07T02:30:00-05:00  (2026-03-07T07:30:00+00:00 UTC)
  why: 2026-03-07 is a Sat matching 'every day'; wall 02:30 America/New_York = UTC-05:00
2026-03-08T03:30:00-04:00  (2026-03-08T07:30:00+00:00 UTC)
  why: 2026-03-08 is a Sun matching 'every day'; wall 02:30 America/New_York = UTC-04:00; 2026-03-08 02:30:00 does not exist in America/New_York (clocks spring forward); gap=shift, moved forward by the gap to 2026-03-08T03:30:00-04:00
2026-03-09T02:30:00-04:00  (2026-03-09T06:30:00+00:00 UTC)
  why: 2026-03-09 is a Mon matching 'every day'; wall 02:30 America/New_York = UTC-04:00
verify: PASS - engine and brute-force oracle agree on 10 occurrence(s) over 10 days
```

2026-03-08 02:30 never happens in New York. Most schedulers silently skip
it or silently move it. ExactWhen makes you say which — and then proves it
did what you said.

## Run it (under a minute, no install)

Requires Python 3.10+ and system tzdata (standard on Linux/macOS; on
Windows `pip install tzdata`).

```bash
git clone https://github.com/putri43/ExactWhen.git
cd ExactWhen
python3 -m exactwhen "every weekday at 09:00 Asia/Makassar" -n 5
python3 -m unittest discover -s tests        # the test suite, one command
```

Optional install for the `exactwhen` console command: `pip install .`

Library use:

```python
from datetime import datetime
from exactwhen import parse, occurrences

sched = parse("every 2 weeks on Mon,Thu at 18:30 Europe/Berlin "
              "starting 2026-12-21")
result = occurrences(sched, datetime.fromisoformat("2026-12-19T00:00:00+01:00"), n=4)
for occ in result.occurrences:
    print(occ.iso(), occ.why)
```

Live demo page: https://putri43.github.io/ExactWhen/

## The idea: never guess

A schedule must state its wall-clock time **and** its IANA time zone.
Interval schedules (`every 2 weeks ...`) must state an anchor
(`starting YYYY-MM-DD`), because without one, which weeks count is
ambiguous. Every calendar trap has an explicit policy with a documented
default. Anything not understood is rejected with the character position:

```
$ python3 -m exactwhen "daily at 24:00 UTC"
error at character 10: hour must be 00-23, got 24
  daily at 24:00 UTC
           ^
hint: did you mean 00:00 of the next day?
```

## Grammar

Core (exactly one):

| Expression | Meaning |
|---|---|
| `daily` / `every day` / `every N days` | every N days (N>1 needs `starting`) |
| `every weekday` / `every weekend` | Mon–Fri / Sat–Sun |
| `every Mon,Thu` | those weekdays, weekly |
| `weekly on Mon` / `every N weeks on Mon,Thu` | weekly, anchored |
| `monthly on day 15` / `monthly on last day` | day of month |
| `monthly on last Friday` / `first Monday` … `fifth Monday` | ordinal weekday |
| `yearly on Feb 29` / `yearly on 25 December` | month + day |
| `every N months on ...` / `every N years on ...` | anchored intervals |

Clauses (any order after the core, each at most once):

| Clause | Meaning |
|---|---|
| `at HH:MM[:SS]` | wall time, 24-hour; `9:30pm` / `9:30 pm` also work. **Required.** |
| `Asia/Makassar` (any IANA name, or `UTC`) | time zone, case-sensitive. **Required.** |
| `starting YYYY-MM-DD` | first eligible local date; anchor for intervals |
| `until YYYY-MM-DD` | last eligible local date, inclusive |
| `until 2026-12-31T23:59:00+08:00` | last eligible instant, inclusive; offset required |
| `for N times` | stop after N occurrences (see count semantics) |
| `except 2026-12-25,2026-12-26` | excluded local dates; repeatable |
| `gap=skip\|shift\|end` | wall time inside a spring-forward gap |
| `overlap=first\|second\|both` | wall time inside a fall-back overlap |
| `short=skip\|clamp` | `monthly on day 29/30/31` in a shorter month |
| `leap=skip\|feb28\|mar1` | `yearly on Feb 29` in a non-leap year |

Keywords are case-insensitive; zone names are not. Input is ASCII only,
max 500 characters.

## Policies and defaults

| Trap | Default | Alternatives |
|---|---|---|
| DST gap (02:30 on spring-forward day) | `gap=skip` — no occurrence that day, reported in notes | `shift` = move forward by the gap (02:30 → 03:30); `end` = first valid instant (03:00) |
| DST overlap (01:30 on fall-back day) | `overlap=first` — the earlier, DST copy | `second`; `both` = two occurrences |
| Short month (`day 31` in February) | `short=skip` | `clamp` = last day of month |
| Feb 29 in a non-leap year | `leap=skip` | `feb28`; `mar1` |
| Fifth weekday that doesn't exist | skip that month | — |

## Semantics worth knowing

- Occurrences are **strictly after** `--after` (default: now);
  `--inclusive` includes an exact match. A naive `--after` is read in the
  schedule's zone.
- **Count**: with `starting`, `for N times` counts from the first
  occurrence on/after the starting date, including ones already past.
  Without `starting`, it counts from the first occurrence after
  `--after`. Excluded dates and gap-skipped days do not consume the
  count. If two scheduled dates collapse onto one instant (Pacific/Apia
  skipped 2011-12-30 entirely; `gap=shift` lands on the next day's
  occurrence), that is one occurrence and consumes the count once.
- `until` a date is inclusive in local time; `until` a datetime is
  inclusive as an instant. Count and until may combine; whichever ends
  the sequence first wins, and the CLI says the sequence ended.
- Every occurrence carries a **why-trace**: which rule matched, the UTC
  offset applied, and any policy that fired. Skipped gap days near the
  requested window are reported as notes, never silently dropped.
- Search horizon is 100 years; a sequence with no occurrence in it (or
  already exhausted) fails loudly with exit code 3 instead of looping.
- Supported years: 1970–2200. Time-zone rules come from the system tz
  database via `zoneinfo`, so future rule changes are only as good as
  your tzdata.

## Verify it yourself: `--verify`

`--verify` re-derives the occurrences with a deliberately dumb
brute-force oracle that scans UTC minute by minute and keeps instants
whose local wall time and date match. It shares the parser and calendar
predicate with the engine but none of the generation logic: no period
stepping, no fold arithmetic; gaps are detected by watching local time
jump forward, overlaps fall out because the scan visits both copies of
the repeated hour. If the two ever disagree, the CLI prints the differing
instants and exits 4.

```bash
python3 -m exactwhen "daily at 01:30 America/New_York overlap=both" \
  --after 2026-10-25T00:00:00-04:00 --verify --verify-days 20
```

The oracle window is capped (~11 years of minutes) and refuses larger
windows instead of running forever.

## Tests

One command, standard library `unittest`, ~20 seconds (most of it is the
oracle property tests scanning minutes):

```bash
python3 -m unittest discover -s tests
```

54 tests covering, by name:

- **Grammar**: weekday/weekend, weekday lists both spellings, am/pm
  (including 12am/12pm), seconds, strict-after vs inclusive, ordinal
  weekdays, fifth-weekday months, last day, yearly both orders.
- **Hostile input**: empty, 600-char, unicode/control characters,
  Feb 30 / Apr 31 / 2023-02-29, 24:00, 09:60, 13pm, unknown zone
  (position asserted), missing time/zone, interval without anchor,
  zero/huge interval and count, duplicate clauses and weekdays, unknown
  policies, irrelevant policies (`leap=` on a daily schedule),
  until-before-starting, naive until datetime, out-of-range years,
  error rendering with caret.
- **Calendar edges**: New York gap (all three policies) and overlap
  (all three), Berlin DST, Lord Howe's 30-minute DST, Apia's skipped
  day, leap policies, century rules (2000 leap, 2100 not, next Feb 29
  after 2096 is 2104), short-month skip/clamp, no-DST zone stability.
- **Sequence rules**: anchored weekly/daily/monthly intervals,
  exceptions, until date/datetime inclusivity, count from starting
  (including past occurrences), count from `--after`, exceptions not
  consuming count, exhausted sequence raising.
- **Oracle agreement**: 11 fixed DST-crossing cases plus 36 seeded
  random schedules across 7 zones (including Chatham +13:45 and
  Kathmandu +05:45), engine vs minute-scanning oracle.
- **CLI**: happy path + verify PASS, JSON shape, exit codes 2 and 3.

Beyond the suite, `tools/fuzz_oracle.py` is a seeded differential fuzz
harness: random schedules across 10 zones (including Lord Howe,
Chatham, Kathmandu and Apia) with random policies, exceptions and
counts, engine vs minute-scanning oracle. Run during development on
19 Dec 2026: **400 cases × 120-day windows, seed 20261219, zero
differences** (~5 minutes; `--cases 20 --days 45` is a quick smoke
run). Any future difference prints the exact expression and start
instant needed to reproduce it.

Not handled, deliberately: cron syntax, free-form natural language
beyond the grammar above, sub-second times, years outside 1970–2200,
and leap seconds (civil time has none in `zoneinfo`).

## Decisions

- **Precision over permissiveness.** Rejecting `every 2 weeks on Mon`
  for lack of an anchor is a feature: two reasonable readers would pick
  different weeks. Same for refusing to guess a time or zone.
- **Defaults are the conservative choice** (skip, first) and are always
  visible: the CLI prints the interpreted schedule including policies,
  and the why-trace names any policy that fired.
- **Stdlib only.** `zoneinfo` carries the IANA database; a dependency
  would add supply-chain risk for no correctness gain. The one real
  cost is Windows needing the `tzdata` package, noted above.
- **The oracle is part of the product, not just the tests.** Judges (and
  users) can check any schedule they invent with `--verify` instead of
  trusting this README.

## AI disclosure

Built during the Code Olympics Winter 2026 window (18–21 Dec 2026) with
an AI coding assistant (Muse) writing the code and tests under human
direction: the lane, project choice, grammar scope and policy defaults
were decided by the entrant, and the test suite — including the
engine-vs-oracle property tests that caught three real bugs during
development (an until-date overflow, a duplicated instant on Apia's
skipped day, and an exhausted sequence not raising) — is the evidence
the code does what this README claims. Commit history shows the build
inside the window.

## License

MIT. See [LICENSE](LICENSE).
