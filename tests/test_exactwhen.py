"""ExactWhen test suite. One command: python3 -m unittest discover -s tests

Groups: grammar, hostile input, calendar edges (DST/leap/short month),
sequence rules (starting/until/count/except), CLI, and property tests that
diff the period-stepping engine against the minute-scanning oracle on
seeded random schedules.
"""

import json
import random
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exactwhen import NoOccurrence, ParseError, occurrences, parse
from exactwhen.oracle import oracle_occurrences

UTC = timezone.utc


def nxt(expr, after, n=5, **kw):
    return [o.iso() for o in occurrences(
        parse(expr), datetime.fromisoformat(after), n=n, **kw).occurrences]


class Grammar(unittest.TestCase):
    def test_weekday_skips_weekend(self):
        # 2026-12-19 is a Saturday.
        self.assertEqual(
            nxt("every weekday at 09:00 Asia/Makassar",
                "2026-12-19T00:00:00+08:00", 3),
            ["2026-12-21T09:00:00+08:00", "2026-12-22T09:00:00+08:00",
             "2026-12-23T09:00:00+08:00"])

    def test_weekend(self):
        self.assertEqual(
            nxt("every weekend at 10:00 UTC", "2026-12-18T00:00:00+00:00", 2),
            ["2026-12-19T10:00:00+00:00", "2026-12-20T10:00:00+00:00"])

    def test_weekday_list_both_spellings(self):
        a = nxt("every Mon,Thu at 18:30 Europe/Berlin",
                "2026-12-19T00:00:00+01:00", 2)
        b = nxt("every monday, thursday at 18:30 Europe/Berlin",
                "2026-12-19T00:00:00+01:00", 2)
        self.assertEqual(a, b)
        self.assertEqual(a[0], "2026-12-21T18:30:00+01:00")

    def test_case_insensitive_keywords_zone_case_sensitive(self):
        self.assertEqual(
            nxt("EVERY WEEKDAY AT 09:00 Asia/Makassar",
                "2026-12-19T00:00:00+08:00", 1),
            ["2026-12-21T09:00:00+08:00"])
        with self.assertRaises(ParseError):
            parse("every weekday at 09:00 asia/makassar")

    def test_am_pm(self):
        self.assertEqual(nxt("daily at 12:00am UTC",
                             "2026-01-01T00:00:00+00:00", 1),
                         ["2026-01-02T00:00:00+00:00"])
        self.assertEqual(nxt("daily at 12:00pm UTC",
                             "2026-01-01T00:00:00+00:00", 1),
                         ["2026-01-01T12:00:00+00:00"])
        self.assertEqual(nxt("daily at 9:30 pm UTC",
                             "2026-01-01T00:00:00+00:00", 1),
                         ["2026-01-01T21:30:00+00:00"])

    def test_seconds(self):
        self.assertEqual(nxt("daily at 09:00:30 UTC",
                             "2026-01-01T00:00:00+00:00", 1),
                         ["2026-01-01T09:00:30+00:00"])

    def test_strictly_after_and_inclusive(self):
        expr = "daily at 09:00 UTC"
        self.assertEqual(nxt(expr, "2026-01-01T09:00:00+00:00", 1),
                         ["2026-01-02T09:00:00+00:00"])
        self.assertEqual(
            nxt(expr, "2026-01-01T09:00:00+00:00", 1, inclusive=True),
            ["2026-01-01T09:00:00+00:00"])

    def test_monthly_ordinals(self):
        self.assertEqual(
            nxt("monthly on last Friday at 17:00 UTC",
                "2026-12-01T00:00:00+00:00", 2),
            ["2026-12-25T17:00:00+00:00", "2027-01-29T17:00:00+00:00"])
        self.assertEqual(
            nxt("monthly on first Monday at 09:00 UTC",
                "2026-12-01T00:00:00+00:00", 1),
            ["2026-12-07T09:00:00+00:00"])

    def test_monthly_fifth_weekday_skips_short_months(self):
        # Feb 2027 has only four Mondays; Mar 2027 has five (29th).
        got = nxt("monthly on fifth Monday at 09:00 UTC",
                  "2027-02-01T00:00:00+00:00", 1)
        self.assertEqual(got, ["2027-03-29T09:00:00+00:00"])

    def test_monthly_last_day(self):
        self.assertEqual(
            nxt("monthly on last day at 23:59 UTC",
                "2027-01-15T00:00:00+00:00", 3),
            ["2027-01-31T23:59:00+00:00", "2027-02-28T23:59:00+00:00",
             "2027-03-31T23:59:00+00:00"])

    def test_yearly_both_orders(self):
        a = nxt("yearly on Dec 25 at 08:00 UTC", "2026-12-26T00:00:00+00:00", 1)
        b = nxt("yearly on 25 December at 08:00 UTC",
                "2026-12-26T00:00:00+00:00", 1)
        self.assertEqual(a, b)
        self.assertEqual(a, ["2027-12-25T08:00:00+00:00"])

    def test_describe_round_trip_shape(self):
        s = parse("every 2 weeks on Mon,Thu at 18:30 Europe/Berlin "
                  "starting 2026-12-21")
        self.assertIn("every 2 weeks on Mon,Thu", s.describe())


class HostileInput(unittest.TestCase):
    def assert_bad(self, expr, fragment=""):
        with self.assertRaises(ParseError) as ctx:
            parse(expr)
        if fragment:
            self.assertIn(fragment, str(ctx.exception))
        return ctx.exception

    def test_empty_and_blank(self):
        self.assert_bad("", "empty")
        self.assert_bad("   \t  ", "empty")

    def test_huge_input(self):
        self.assert_bad("every day at 09:00 UTC " + "x" * 600, "limit")

    def test_unicode_and_control(self):
        self.assert_bad("every weekday at 09:00 Asia/Makassar — please",
                        "non-ASCII")
        self.assert_bad("daily at 09:00 UTC\x00", "control")
        self.assert_bad("daily at 09:00 UTC\u200b", "non-ASCII")

    def test_impossible_dates(self):
        self.assert_bad("yearly on Feb 30 at 09:00 UTC", "never exists")
        self.assert_bad("yearly on Apr 31 at 09:00 UTC", "never exists")
        self.assert_bad("daily at 09:00 UTC starting 2026-02-30",
                        "not a real calendar date")
        self.assert_bad("daily at 09:00 UTC except 2023-02-29",
                        "not a real calendar date")

    def test_impossible_times(self):
        self.assert_bad("daily at 24:00 UTC", "00-23")
        self.assert_bad("daily at 09:60 UTC", "00-59")
        self.assert_bad("daily at 13:00pm UTC", "1-12")
        self.assert_bad("daily at 9:5 UTC", "expected a time")

    def test_unknown_zone(self):
        err = self.assert_bad("daily at 09:00 Mars/Olympus",
                              "unknown time zone")
        self.assertEqual(err.position, len("daily at 09:00 "))

    def test_missing_time_or_zone_never_guessed(self):
        self.assert_bad("every weekday Asia/Makassar", "no time given")
        self.assert_bad("every weekday at 09:00", "no time zone given")

    def test_interval_needs_anchor(self):
        self.assert_bad("every 2 weeks on Mon at 09:00 UTC", "anchor")
        self.assert_bad("every 3 days at 09:00 UTC", "anchor")
        parse("every 3 days at 09:00 UTC starting 2026-01-01")  # ok

    def test_bad_intervals_and_counts(self):
        self.assert_bad("every 0 days at 09:00 UTC starting 2026-01-01",
                        "between 1 and")
        self.assert_bad("daily at 09:00 UTC for 0 times", "between 1 and")
        self.assert_bad("daily at 09:00 UTC for 999999999 times",
                        "between 1 and")

    def test_duplicates_rejected(self):
        self.assert_bad("daily at 09:00 UTC at 10:00", "duplicate")
        self.assert_bad("every Mon,Mon at 09:00 UTC", "twice")
        self.assert_bad("daily at 09:00 UTC gap=skip gap=shift",
                        "duplicate")

    def test_unknown_words_and_policies(self):
        self.assert_bad("every fortnight at 09:00 UTC", "unknown frequency")
        self.assert_bad("daily at 09:00 UTC gap=teleport", "gap= must be")
        self.assert_bad("daily at 09:00 UTC color=blue", "unknown policy")
        self.assert_bad("sometimes at 09:00 UTC", "must start with")

    def test_irrelevant_policies_rejected(self):
        self.assert_bad("daily at 09:00 UTC leap=feb28", "leap= only")
        self.assert_bad("monthly on day 15 at 09:00 UTC short=clamp",
                        "short= only")

    def test_until_before_starting(self):
        self.assert_bad("daily at 09:00 UTC starting 2026-06-01 "
                        "until 2026-05-01", "before")

    def test_naive_until_datetime_rejected(self):
        self.assert_bad("daily at 09:00 UTC until 2026-12-31T23:59:00",
                        "UTC offset")

    def test_year_range(self):
        self.assert_bad("daily at 09:00 UTC starting 1066-01-01",
                        "between 1970 and 2200")

    def test_error_render_points_at_token(self):
        expr = "daily at 25:00 UTC"
        try:
            parse(expr)
            self.fail("should have raised")
        except ParseError as exc:
            rendered = exc.render(expr)
            self.assertIn("^", rendered)
            self.assertIn("character 10", rendered)


class CalendarEdges(unittest.TestCase):
    def test_dst_gap_skip_default(self):
        # America/New_York springs forward 2026-03-08 02:00 -> 03:00.
        result = occurrences(parse("daily at 02:30 America/New_York"),
                             datetime.fromisoformat(
                                 "2026-03-07T00:00:00-05:00"), n=2)
        self.assertEqual([o.iso() for o in result.occurrences],
                         ["2026-03-07T02:30:00-05:00",
                          "2026-03-09T02:30:00-04:00"])
        self.assertTrue(any("gap=skip" in n for n in result.notes))

    def test_dst_gap_shift_and_end(self):
        after = "2026-03-08T00:00:00-05:00"
        self.assertEqual(
            nxt("daily at 02:30 America/New_York gap=shift", after, 1),
            ["2026-03-08T03:30:00-04:00"])
        self.assertEqual(
            nxt("daily at 02:30 America/New_York gap=end", after, 1),
            ["2026-03-08T03:00:00-04:00"])

    def test_dst_overlap_policies(self):
        # Fall back 2026-11-01: 01:30 happens at -04:00 and again -05:00.
        after = "2026-11-01T00:00:00-04:00"
        self.assertEqual(
            nxt("daily at 01:30 America/New_York overlap=first", after, 1),
            ["2026-11-01T01:30:00-04:00"])
        self.assertEqual(
            nxt("daily at 01:30 America/New_York overlap=second", after, 1),
            ["2026-11-01T01:30:00-05:00"])
        self.assertEqual(
            nxt("daily at 01:30 America/New_York overlap=both", after, 2),
            ["2026-11-01T01:30:00-04:00", "2026-11-01T01:30:00-05:00"])

    def test_berlin_dst(self):
        # Europe/Berlin springs forward 2026-03-29 02:00 -> 03:00.
        self.assertEqual(
            nxt("daily at 02:30 Europe/Berlin gap=shift",
                "2026-03-29T00:00:00+01:00", 1),
            ["2026-03-29T03:30:00+02:00"])

    def test_lord_howe_half_hour_dst(self):
        # Australia/Lord_Howe shifts by 30 minutes: 2026-10-04 02:00 ->
        # 02:30, so 02:15 does not exist that day.
        self.assertEqual(
            nxt("daily at 02:15 Australia/Lord_Howe gap=shift",
                "2026-10-04T00:00:00+10:30", 1),
            ["2026-10-04T02:45:00+11:00"])
        self.assertEqual(
            nxt("daily at 02:15 Australia/Lord_Howe gap=end",
                "2026-10-04T00:00:00+10:30", 1),
            ["2026-10-04T02:30:00+11:00"])

    def test_apia_skipped_day(self):
        # Pacific/Apia skipped 2011-12-30 entirely (UTC-10 -> UTC+14).
        self.assertEqual(
            nxt("daily at 09:00 Pacific/Apia gap=shift",
                "2011-12-29T12:00:00-10:00", 2),
            ["2011-12-31T09:00:00+14:00", "2012-01-01T09:00:00+14:00"])
        skipped = nxt("daily at 09:00 Pacific/Apia",
                      "2011-12-29T12:00:00-10:00", 1)
        self.assertEqual(skipped, ["2011-12-31T09:00:00+14:00"])

    def test_leap_year_policies(self):
        after = "2027-01-01T00:00:00+00:00"
        self.assertEqual(nxt("yearly on Feb 29 at 12:00 UTC", after, 1),
                         ["2028-02-29T12:00:00+00:00"])
        self.assertEqual(
            nxt("yearly on Feb 29 at 12:00 UTC leap=feb28", after, 2),
            ["2027-02-28T12:00:00+00:00", "2028-02-29T12:00:00+00:00"])
        self.assertEqual(
            nxt("yearly on Feb 29 at 12:00 UTC leap=mar1", after, 2),
            ["2027-03-01T12:00:00+00:00", "2028-02-29T12:00:00+00:00"])

    def test_century_leap_rules(self):
        # 2100 is not a leap year; after 2096 the next Feb 29 is 2104.
        self.assertEqual(
            nxt("yearly on Feb 29 at 12:00 UTC",
                "2096-03-01T00:00:00+00:00", 1),
            ["2104-02-29T12:00:00+00:00"])
        # 2000 was a leap year.
        self.assertEqual(
            nxt("yearly on Feb 29 at 12:00 UTC",
                "1999-01-01T00:00:00+00:00", 1),
            ["2000-02-29T12:00:00+00:00"])

    def test_short_month_skip_and_clamp(self):
        after = "2027-01-30T00:00:00+00:00"
        self.assertEqual(
            nxt("monthly on day 31 at 09:00 UTC", after, 2),
            ["2027-01-31T09:00:00+00:00", "2027-03-31T09:00:00+00:00"])
        self.assertEqual(
            nxt("monthly on day 31 at 09:00 UTC short=clamp", after, 3),
            ["2027-01-31T09:00:00+00:00", "2027-02-28T09:00:00+00:00",
             "2027-03-31T09:00:00+00:00"])

    def test_no_dst_zone_offset_stable(self):
        got = nxt("daily at 09:00 Asia/Makassar",
                  "2026-01-01T00:00:00+08:00", 3)
        self.assertTrue(all(g.endswith("+08:00") for g in got))


class SequenceRules(unittest.TestCase):
    def test_interval_anchor_weekly(self):
        # Anchor week of Mon 2026-12-21; fires that week, skips next.
        self.assertEqual(
            nxt("every 2 weeks on Mon,Thu at 18:30 Europe/Berlin "
                "starting 2026-12-21", "2026-12-19T00:00:00+01:00", 4),
            ["2026-12-21T18:30:00+01:00", "2026-12-24T18:30:00+01:00",
             "2027-01-04T18:30:00+01:00", "2027-01-07T18:30:00+01:00"])

    def test_interval_daily_and_monthly(self):
        self.assertEqual(
            nxt("every 3 days at 09:00 UTC starting 2026-01-01",
                "2026-01-01T10:00:00+00:00", 2),
            ["2026-01-04T09:00:00+00:00", "2026-01-07T09:00:00+00:00"])
        self.assertEqual(
            nxt("every 2 months on day 15 at 09:00 UTC "
                "starting 2026-01-10", "2026-01-01T00:00:00+00:00", 3),
            ["2026-01-15T09:00:00+00:00", "2026-03-15T09:00:00+00:00",
             "2026-05-15T09:00:00+00:00"])

    def test_exceptions(self):
        self.assertEqual(
            nxt("daily at 09:00 UTC except 2026-12-25,2026-12-26",
                "2026-12-24T10:00:00+00:00", 2),
            ["2026-12-27T09:00:00+00:00", "2026-12-28T09:00:00+00:00"])

    def test_until_date_inclusive(self):
        result = occurrences(
            parse("daily at 09:00 UTC until 2026-01-03"),
            datetime.fromisoformat("2026-01-01T00:00:00+00:00"), n=10)
        self.assertEqual(len(result.occurrences), 3)
        self.assertTrue(result.ended)

    def test_until_datetime(self):
        result = occurrences(
            parse("daily at 09:00 UTC until 2026-01-03T09:00:00+00:00"),
            datetime.fromisoformat("2026-01-01T00:00:00+00:00"), n=10)
        self.assertEqual(len(result.occurrences), 3)

    def test_count_from_starting_includes_past(self):
        # 5 occurrences from Jan 1; asking on Jan 4 leaves Jan 4 and 5.
        result = occurrences(
            parse("daily at 09:00 UTC starting 2026-01-01 for 5 times"),
            datetime.fromisoformat("2026-01-04T00:00:00+00:00"), n=10)
        self.assertEqual([o.iso() for o in result.occurrences],
                         ["2026-01-04T09:00:00+00:00",
                          "2026-01-05T09:00:00+00:00"])
        self.assertTrue(result.ended)

    def test_count_without_starting_counts_from_after(self):
        result = occurrences(
            parse("daily at 09:00 UTC for 2 times"),
            datetime.fromisoformat("2026-01-01T10:00:00+00:00"), n=10)
        self.assertEqual(len(result.occurrences), 2)
        self.assertEqual(result.occurrences[0].iso(),
                         "2026-01-02T09:00:00+00:00")

    def test_exceptions_do_not_consume_count(self):
        result = occurrences(
            parse("daily at 09:00 UTC starting 2026-01-01 for 2 times "
                  "except 2026-01-02"),
            datetime.fromisoformat("2025-12-31T00:00:00+00:00"), n=10)
        self.assertEqual([o.iso() for o in result.occurrences],
                         ["2026-01-01T09:00:00+00:00",
                          "2026-01-03T09:00:00+00:00"])

    def test_exhausted_sequence_raises(self):
        with self.assertRaises(NoOccurrence):
            occurrences(parse("daily at 09:00 UTC starting 2026-01-01 "
                              "for 1 times"),
                        datetime.fromisoformat("2026-06-01T00:00:00+00:00"))

    def test_why_trace_present(self):
        result = occurrences(parse("every weekday at 09:00 Asia/Makassar"),
                             datetime.fromisoformat(
                                 "2026-12-19T00:00:00+08:00"), n=1)
        why = result.occurrences[0].why
        self.assertIn("Mon", why)
        self.assertIn("UTC+08:00", why)


class OracleAgreement(unittest.TestCase):
    """Engine vs brute-force oracle: fixed cases + seeded random schedules."""

    def assert_agrees(self, expr, after_iso, days):
        sched = parse(expr)
        after = datetime.fromisoformat(after_iso)
        end = after + timedelta(days=days)
        engine = [o.utc for o in occurrences(
            sched, after, n=100_000, end=end,
            raise_if_empty=False).occurrences]
        oracle = [o.astimezone(UTC)
                  for o in oracle_occurrences(sched, after, end)]
        self.assertEqual(engine, oracle, f"{expr} after {after_iso}")

    def test_fixed_cases_across_dst(self):
        cases = [
            ("daily at 02:30 America/New_York gap=shift",
             "2026-03-01T00:00:00-05:00", 30),
            ("daily at 02:30 America/New_York gap=end",
             "2026-03-01T00:00:00-05:00", 30),
            ("daily at 01:30 America/New_York overlap=both",
             "2026-10-25T00:00:00-04:00", 20),
            ("daily at 01:30 America/New_York overlap=second",
             "2026-10-25T00:00:00-04:00", 20),
            ("every weekday at 09:00 Europe/Berlin",
             "2026-03-20T00:00:00+01:00", 30),
            ("monthly on last Friday at 17:00 Australia/Lord_Howe",
             "2026-09-01T00:00:00+10:30", 90),
            ("daily at 09:00 Pacific/Apia gap=shift",
             "2011-12-25T00:00:00-10:00", 15),
            ("every 2 weeks on Mon,Thu at 18:30 Europe/Berlin "
             "starting 2026-12-21", "2026-12-19T00:00:00+01:00", 60),
            ("monthly on day 31 at 09:00 UTC short=clamp",
             "2027-01-01T00:00:00+00:00", 200),
            ("yearly on Feb 29 at 12:00 UTC leap=mar1",
             "2027-01-01T00:00:00+00:00", 800),
            ("daily at 09:00 UTC starting 2026-01-01 for 40 times "
             "except 2026-01-10", "2026-01-20T00:00:00+00:00", 60),
        ]
        for expr, after, days in cases:
            with self.subTest(expr=expr):
                self.assert_agrees(expr, after, days)

    def test_seeded_random_schedules(self):
        rng = random.Random(20261219)
        zones = ["UTC", "Asia/Makassar", "Europe/Berlin",
                 "America/New_York", "Australia/Lord_Howe",
                 "Pacific/Chatham", "Asia/Kathmandu"]
        cores = [
            "daily", "every weekday", "every weekend",
            "every Mon,Wed,Fri", "every Tue", "monthly on day 15",
            "monthly on day 31 short=clamp", "monthly on last Friday",
            "monthly on second Tuesday", "monthly on last day",
            "yearly on Feb 29 leap=feb28", "yearly on Dec 25",
            "every 3 days starting 2026-02-20",
            "every 2 weeks on Mon,Thu starting 2026-02-16",
            "every 2 months on day 10 starting 2026-01-05",
        ]
        for i in range(36):
            core = rng.choice(cores)
            zone = rng.choice(zones)
            hour, minute = rng.choice([0, 1, 2, 3, 9, 12, 23]), \
                rng.choice([0, 15, 30, 45])
            gap = rng.choice(["skip", "shift", "end"])
            overlap = rng.choice(["first", "second", "both"])
            expr = (f"{core} at {hour:02d}:{minute:02d} {zone} "
                    f"gap={gap} overlap={overlap}")
            with self.subTest(expr=expr):
                self.assert_agrees(expr, "2026-02-15T00:00:00+00:00", 90)


class Cli(unittest.TestCase):
    def run_cli(self, *args):
        root = Path(__file__).resolve().parent.parent
        return subprocess.run(
            [sys.executable, "-m", "exactwhen", *args],
            capture_output=True, text=True, cwd=root, timeout=60)

    def test_cli_happy_and_verify(self):
        proc = self.run_cli("daily at 02:30 America/New_York gap=shift",
                            "--after", "2026-03-07T00:00:00-05:00",
                            "-n", "3", "--verify", "--verify-days", "10")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("2026-03-08T03:30:00-04:00", proc.stdout)
        self.assertIn("verify: PASS", proc.stdout)

    def test_cli_json(self):
        proc = self.run_cli("every weekday at 09:00 Asia/Makassar",
                            "--after", "2026-12-19T00:00:00+08:00",
                            "-n", "2", "--json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["occurrences"][0]["local"],
                         "2026-12-21T09:00:00+08:00")
        self.assertIn("why", payload["occurrences"][0])

    def test_cli_bad_input_exit_2(self):
        proc = self.run_cli("daily at 24:00 UTC")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error at character", proc.stderr)

    def test_cli_huge_input_error_is_bounded(self):
        proc = self.run_cli("x" * 100000)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("the limit is 500", proc.stderr)
        self.assertLess(len(proc.stderr), 500)

    def test_cli_control_characters_not_echoed_raw(self):
        proc = self.run_cli("daily\x1b[31m at 09:00 UTC")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("\x1b", proc.stderr)

    def test_cli_no_occurrence_exit_3(self):
        proc = self.run_cli("daily at 09:00 UTC starting 2026-01-01 "
                            "for 1 times",
                            "--after", "2026-06-01T00:00:00+00:00")
        self.assertEqual(proc.returncode, 3)


if __name__ == "__main__":
    unittest.main()
