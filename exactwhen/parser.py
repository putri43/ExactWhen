"""Parser for ExactWhen schedule expressions.

Design rule: never guess. A schedule must state its wall-clock time and its
IANA time zone, interval schedules must state their anchor date, and every
ambiguous calendar case (DST gap, DST overlap, short month, Feb 29) has an
explicit policy with a documented default. Anything the parser does not
understand is rejected with the character position of the offending token.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_INPUT_CHARS = 500
MIN_YEAR, MAX_YEAR = 1970, 2200
MAX_INTERVAL = 10_000
MAX_COUNT = 100_000

WEEKDAYS = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
WEEKDAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7,
    "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12,
    "december": 12,
}
MONTH_NAMES = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4,
            "fifth": 5, "last": -1}
GAP_POLICIES = ("skip", "shift", "end")
OVERLAP_POLICIES = ("first", "second", "both")
SHORT_POLICIES = ("skip", "clamp")
LEAP_POLICIES = ("skip", "feb28", "mar1")


class ParseError(ValueError):
    """A schedule expression was rejected. Carries the exact position."""

    def __init__(self, message: str, position: int = 0, hint: str = ""):
        self.message = message
        self.position = position
        self.hint = hint
        super().__init__(message)

    def render(self, source: str) -> str:
        lines = [f"error at character {self.position + 1}: {self.message}"]
        if source:
            # Show a bounded window around the error, never the whole
            # hostile input: a 100k-character expression must not echo
            # 100k characters back, and control characters (newlines,
            # ANSI escapes) must not reach the terminal raw.
            start = max(0, min(self.position - 30, len(source) - 70))
            end = min(len(source), start + 70)
            window = "".join(
                ch if ch.isprintable() else "·"
                for ch in source[start:end])
            prefix = "…" if start > 0 else ""
            suffix = "…" if end < len(source) else ""
            lines.append(f"  {prefix}{window}{suffix}")
            caret = len(prefix) + max(0, min(self.position, end) - start)
            lines.append("  " + " " * caret + "^")
        if self.hint:
            lines.append(f"hint: {self.hint}")
        return "\n".join(lines)


@dataclass(frozen=True)
class Token:
    text: str
    pos: int

    @property
    def lower(self) -> str:
        return self.text.lower()


@dataclass
class Schedule:
    raw: str
    freq: str                       # daily | weekly | monthly | yearly
    interval: int = 1
    weekdays: frozenset = frozenset()        # weekly
    month_day: object = None                 # monthly: int 1-31 or "last"
    ordinal_weekday: object = None           # monthly: (ordinal, weekday)
    year_month: int = 0                      # yearly
    year_day: int = 0                        # yearly
    hour: int = 0
    minute: int = 0
    second: int = 0
    tz_name: str = "UTC"
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))
    starting: date | None = None
    until_date: date | None = None
    until_dt: datetime | None = None
    count: int | None = None
    exceptions: frozenset = frozenset()
    gap: str = "skip"               # DST spring-forward: skip|shift|end
    overlap: str = "first"          # DST fall-back: first|second|both
    short: str = "skip"             # monthly day 29-31 in short month
    leap: str = "skip"              # yearly Feb 29 in a non-leap year

    # -- calendar predicate, shared vocabulary for engine and oracle ------
    def _month_day_for(self, year: int, month: int) -> int | None:
        """Day-of-month this schedule fires on, or None if it skips."""
        last = calendar.monthrange(year, month)[1]
        if self.ordinal_weekday is not None:
            ordinal, weekday = self.ordinal_weekday
            if ordinal == -1:
                d = date(year, month, last)
                return last - (d.weekday() - weekday) % 7
            first_wd = date(year, month, 1).weekday()
            day = 1 + (weekday - first_wd) % 7 + (ordinal - 1) * 7
            return day if day <= last else None
        if self.month_day == "last":
            return last
        if self.month_day <= last:
            return self.month_day
        return last if self.short == "clamp" else None

    def matches_date(self, d: date) -> bool:
        """True if local date `d` is a scheduled date (before DST policy)."""
        if self.starting is not None and d < self.starting:
            return False
        if self.until_date is not None and d > self.until_date:
            return False
        if d in self.exceptions:
            return False
        if self.freq == "daily":
            if self.interval == 1:
                return True
            return (d - self.starting).days % self.interval == 0
        if self.freq == "weekly":
            if d.weekday() not in self.weekdays:
                return False
            if self.interval == 1:
                return True
            monday = d - timedelta(days=d.weekday())
            anchor = self.starting - timedelta(days=self.starting.weekday())
            return ((monday - anchor).days // 7) % self.interval == 0
        if self.freq == "monthly":
            if self.interval > 1:
                diff = (d.year - self.starting.year) * 12 + \
                    (d.month - self.starting.month)
                if diff % self.interval != 0:
                    return False
            return self._month_day_for(d.year, d.month) == d.day
        # yearly, with the Feb 29 leap policy
        if self.interval > 1 and \
                (d.year - self.starting.year) % self.interval != 0:
            return False
        if (self.year_month, self.year_day) == (2, 29) and \
                not calendar.isleap(d.year):
            if self.leap == "feb28":
                return (d.month, d.day) == (2, 28)
            if self.leap == "mar1":
                return (d.month, d.day) == (3, 1)
            return False
        return (d.month, d.day) == (self.year_month, self.year_day)

    def core(self) -> str:
        """The frequency part alone, e.g. 'every 2 weeks on Mon,Thu'."""
        every = "" if self.interval == 1 else f"{self.interval} "
        plural = "" if self.interval == 1 else "s"
        if self.freq == "daily":
            return f"every {every}day{plural}"
        if self.freq == "weekly":
            days = ",".join(WEEKDAY_NAMES[w] for w in sorted(self.weekdays))
            return f"every {every}week{plural} on {days}"
        if self.freq == "monthly":
            if self.ordinal_weekday is not None:
                ordinal, weekday = self.ordinal_weekday
                name = "last" if ordinal == -1 else \
                    [k for k, v in ORDINALS.items() if v == ordinal][0]
                what = f"the {name} {WEEKDAY_NAMES[weekday]}"
            elif self.month_day == "last":
                what = "the last day"
            else:
                what = f"day {self.month_day}"
            return f"every {every}month{plural} on {what}"
        return (f"every {every}year{plural} on "
                f"{MONTH_NAMES[self.year_month]} {self.year_day}")

    def describe(self) -> str:
        t = f"{self.hour:02d}:{self.minute:02d}"
        if self.second:
            t += f":{self.second:02d}"
        core = self.core()
        parts = [f"{core} at {t} {self.tz_name}"]
        if self.starting:
            parts.append(f"starting {self.starting.isoformat()}")
        if self.until_date:
            parts.append(f"until {self.until_date.isoformat()}")
        if self.until_dt:
            parts.append(f"until {self.until_dt.isoformat()}")
        if self.count is not None:
            parts.append(f"for {self.count} time(s)")
        if self.exceptions:
            ex = ",".join(sorted(d.isoformat() for d in self.exceptions))
            parts.append(f"except {ex}")
        parts.append(f"gap={self.gap} overlap={self.overlap}")
        if self.freq == "monthly" and isinstance(self.month_day, int) \
                and self.month_day > 28:
            parts.append(f"short={self.short}")
        if (self.year_month, self.year_day) == (2, 29):
            parts.append(f"leap={self.leap}")
        return ", ".join(parts)


class _Parser:
    def __init__(self, source: str):
        self.source = source
        self.tokens = [Token(m.group(), m.start())
                       for m in re.finditer(r"\S+", source)]
        self.i = 0
        self.sched = Schedule(raw=source, freq="")
        self.seen: dict[str, Token] = {}
        self.interval_token: Token | None = None

    # -- token helpers -----------------------------------------------------
    def peek(self) -> Token | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def next(self, what: str) -> Token:
        tok = self.peek()
        if tok is None:
            raise ParseError(
                f"unexpected end of expression, expected {what}",
                len(self.source.rstrip()))
        self.i += 1
        return tok

    def error(self, tok: Token, message: str, hint: str = ""):
        raise ParseError(message, tok.pos, hint)

    def mark_seen(self, key: str, tok: Token):
        if key in self.seen:
            self.error(tok, f"duplicate '{key}' clause",
                       "state each clause once; ExactWhen does not merge "
                       "conflicting clauses")
        self.seen[key] = tok

    # -- scalar values ------------------------------------------------------
    def parse_int(self, tok: Token, what: str, lo: int, hi: int) -> int:
        if not re.fullmatch(r"[0-9]+", tok.text):
            self.error(tok, f"expected {what}, got '{tok.text}'")
        value = int(tok.text)
        if not lo <= value <= hi:
            self.error(tok, f"{what} must be between {lo} and {hi}, "
                            f"got {value}")
        return value

    def parse_date(self, tok: Token, what: str = "a date") -> date:
        m = re.fullmatch(r"([0-9]{4})-([0-9]{2})-([0-9]{2})", tok.text)
        if not m:
            self.error(tok, f"expected {what} as YYYY-MM-DD, "
                            f"got '{tok.text}'")
        year, month, day = (int(g) for g in m.groups())
        if not MIN_YEAR <= year <= MAX_YEAR:
            self.error(tok, f"year must be between {MIN_YEAR} and "
                            f"{MAX_YEAR}, got {year}")
        try:
            return date(year, month, day)
        except ValueError:
            self.error(tok, f"'{tok.text}' is not a real calendar date",
                       "check the month length and leap years")

    def parse_time(self, tok: Token):
        text = tok.text
        suffix = None
        m = re.fullmatch(r"([0-9]{1,2})(?::([0-9]{2})(?::([0-9]{2}))?)?"
                         r"(am|pm)?", text, re.IGNORECASE)
        if not m:
            self.error(tok, f"expected a time like 09:00 or 9:30pm, "
                            f"got '{text}'")
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        second = int(m.group(3) or 0)
        suffix = m.group(4).lower() if m.group(4) else None
        nxt = self.peek()
        if suffix is None and nxt is not None and \
                nxt.lower in ("am", "pm"):
            suffix = nxt.lower
            self.i += 1
        if minute > 59 or second > 59:
            self.error(tok, f"minutes and seconds must be 00-59 in "
                            f"'{text}'")
        if suffix:
            if not 1 <= hour <= 12:
                self.error(tok, f"hour with am/pm must be 1-12, "
                                f"got {hour}")
            hour = hour % 12 + (12 if suffix == "pm" else 0)
        elif hour > 23:
            hint = "did you mean 00:00 of the next day?" if hour == 24 \
                else "use 24-hour time 00:00-23:59, or add am/pm"
            self.error(tok, f"hour must be 00-23, got {hour}", hint)
        self.sched.hour, self.sched.minute, self.sched.second = \
            hour, minute, second

    def parse_weekday_list(self) -> frozenset:
        days: set[int] = set()
        while True:
            tok = self.next("a weekday name")
            for part in tok.text.split(","):
                if part == "":
                    continue
                if part.lower() not in WEEKDAYS:
                    self.error(tok, f"unknown weekday '{part}'",
                               "use Mon, Tue, Wed, Thu, Fri, Sat, Sun "
                               "(full names also work)")
                day = WEEKDAYS[part.lower()]
                if day in days:
                    self.error(tok, f"weekday '{part}' listed twice")
                days.add(day)
            if not tok.text.endswith(","):
                break
            if self.peek() is None:
                self.error(tok, "weekday list ends with a dangling comma")
        if not days:
            self.error(self.tokens[self.i - 1], "no weekday given")
        return frozenset(days)

    # -- grammar ------------------------------------------------------------
    def parse(self) -> Schedule:
        self._check_characters()
        if not self.tokens:
            raise ParseError("empty schedule expression", 0,
                             "try: every weekday at 09:00 Asia/Makassar")
        self._parse_core()
        self._parse_modifiers()
        self._validate()
        return self.sched

    def _check_characters(self):
        if len(self.source) > MAX_INPUT_CHARS:
            raise ParseError(
                f"expression is {len(self.source)} characters; the limit "
                f"is {MAX_INPUT_CHARS}", MAX_INPUT_CHARS)
        for idx, ch in enumerate(self.source):
            if ord(ch) > 127:
                raise ParseError(
                    f"non-ASCII character {ch!r} is not allowed", idx,
                    "use plain ASCII; check for smart quotes or dashes "
                    "pasted from a document")
            if ord(ch) < 32 and ch not in "\t":
                raise ParseError("control character is not allowed", idx)

    def _parse_core(self):
        s = self.sched
        tok = self.next("'every', 'daily', 'weekly', 'monthly' or 'yearly'")
        word = tok.lower
        if word in ("daily", "weekly", "monthly", "yearly"):
            s.freq = {"daily": "daily", "weekly": "weekly",
                      "monthly": "monthly", "yearly": "yearly"}[word]
            if s.freq != "daily":
                self._parse_on_clause()
            return
        if word != "every":
            self.error(tok, f"expression must start with 'every', 'daily', "
                            f"'weekly', 'monthly' or 'yearly', "
                            f"got '{tok.text}'",
                       "try: every weekday at 09:00 Asia/Makassar")
        nxt = self.peek()
        if nxt is None:
            self.error(tok, "'every' must be followed by a frequency")
        if nxt.lower in ("weekday", "weekdays"):
            self.i += 1
            s.freq, s.weekdays = "weekly", frozenset(range(5))
            return
        if nxt.lower in ("weekend", "weekends"):
            self.i += 1
            s.freq, s.weekdays = "weekly", frozenset({5, 6})
            return
        if nxt.lower in WEEKDAYS or "," in nxt.text and \
                nxt.text.split(",")[0].lower() in WEEKDAYS:
            s.freq = "weekly"
            s.weekdays = self.parse_weekday_list()
            return
        if re.fullmatch(r"[0-9]+", nxt.text):
            self.i += 1
            self.interval_token = nxt
            s.interval = self.parse_int(nxt, "an interval", 1, MAX_INTERVAL)
            unit = self.next("day(s), week(s), month(s) or year(s)")
        else:
            unit = self.next("day, week, month, year, weekday, weekend "
                             "or a weekday name")
        units = {"day": "daily", "days": "daily", "week": "weekly",
                 "weeks": "weekly", "month": "monthly", "months": "monthly",
                 "year": "yearly", "years": "yearly"}
        if unit.lower not in units:
            self.error(unit, f"unknown frequency '{unit.text}'",
                       "use day(s), week(s), month(s), year(s), weekday, "
                       "weekend, or weekday names like Mon,Thu")
        if s.interval == 1 and unit.lower.endswith("s") and \
                self.interval_token is None:
            self.error(unit, f"'every {unit.text}' needs an interval",
                       f"write 'every {unit.lower[:-1]}' or "
                       f"'every 2 {unit.lower}'")
        s.freq = units[unit.lower]
        if s.freq != "daily":
            self._parse_on_clause()

    def _parse_on_clause(self):
        s = self.sched
        tok = self.next("'on'")
        if tok.lower != "on":
            self.error(tok, f"expected 'on' after the frequency, "
                            f"got '{tok.text}'",
                       "examples: every week on Mon; monthly on day 15; "
                       "yearly on Feb 29")
        if s.freq == "weekly":
            s.weekdays = self.parse_weekday_list()
        elif s.freq == "monthly":
            self._parse_monthly_on()
        else:
            self._parse_yearly_on()

    def _parse_monthly_on(self):
        s = self.sched
        tok = self.next("'day N', 'last day', or an ordinal weekday")
        if tok.lower == "the":
            tok = self.next("'day N', 'last day', or an ordinal weekday")
        if tok.lower == "day":
            num = self.next("a day of the month, 1-31")
            s.month_day = self.parse_int(num, "a day of the month", 1, 31)
            return
        if tok.lower in ORDINALS:
            nxt = self.next("a weekday name or 'day'")
            if nxt.lower == "day":
                if tok.lower != "last":
                    self.error(tok, f"'{tok.text} day' is not a monthly "
                                    f"rule", "use 'last day' or "
                                    "'day N'")
                s.month_day = "last"
                return
            if nxt.lower not in WEEKDAYS:
                self.error(nxt, f"expected a weekday name after "
                                f"'{tok.text}', got '{nxt.text}'")
            s.ordinal_weekday = (ORDINALS[tok.lower], WEEKDAYS[nxt.lower])
            return
        if re.fullmatch(r"[0-9]+", tok.text):
            s.month_day = self.parse_int(tok, "a day of the month", 1, 31)
            return
        self.error(tok, f"expected 'day N', 'last day', or e.g. "
                        f"'last Friday', got '{tok.text}'")

    def _parse_yearly_on(self):
        s = self.sched
        first = self.next("a month and day, e.g. Feb 29")
        second = self.next("a month and day, e.g. Feb 29")
        if first.lower in MONTHS and re.fullmatch(r"[0-9]+", second.text):
            month, day_tok = MONTHS[first.lower], second
        elif second.lower in MONTHS and re.fullmatch(r"[0-9]+", first.text):
            month, day_tok = MONTHS[second.lower], first
        else:
            self.error(first, f"expected a month and day like 'Feb 29', "
                              f"got '{first.text} {second.text}'")
        day = self.parse_int(day_tok, "a day of the month", 1, 31)
        # Feb 29 is allowed (leap policy decides); Feb 30 never exists.
        max_day = 29 if month == 2 else calendar.monthrange(2001, month)[1]
        if day > max_day:
            self.error(day_tok, f"{MONTH_NAMES[month]} {day} never exists",
                       f"{MONTH_NAMES[month]} has at most {max_day} days")
        s.year_month, s.year_day = month, day

    def _parse_modifiers(self):
        s = self.sched
        while self.peek() is not None:
            tok = self.next("a clause")
            word = tok.lower
            if word == "at":
                self.mark_seen("at", tok)
                self.parse_time(self.next("a time after 'at'"))
            elif word == "in":
                self.mark_seen("timezone", tok)
                self._parse_timezone(self.next("a time zone after 'in'"))
            elif word == "except":
                self._parse_exceptions()
            elif word == "until":
                self.mark_seen("until", tok)
                self._parse_until(self.next("a date after 'until'"))
            elif word == "for":
                self.mark_seen("for", tok)
                num = self.next("a count after 'for'")
                s.count = self.parse_int(num, "a count", 1, MAX_COUNT)
                unit = self.next("'times' after the count")
                if unit.lower not in ("time", "times"):
                    self.error(unit, f"expected 'times' after the count, "
                                     f"got '{unit.text}'")
            elif word in ("starting", "from"):
                self.mark_seen("starting", tok)
                s.starting = self.parse_date(
                    self.next("a date after 'starting'"))
            elif "=" in tok.text:
                self._parse_policy(tok)
            elif "/" in tok.text or word in ("utc", "gmt"):
                self.mark_seen("timezone", tok)
                self._parse_timezone(tok)
            else:
                self.error(tok, f"unexpected '{tok.text}'",
                           "clauses are: at HH:MM, an IANA time zone, "
                           "starting DATE, until DATE, for N times, "
                           "except DATE, gap=/overlap=/short=/leap=")

    def _parse_timezone(self, tok: Token):
        name = "UTC" if tok.lower in ("utc", "gmt") else tok.text
        try:
            tz = ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            self.error(tok, f"unknown time zone '{tok.text}'",
                       "use an IANA name like Asia/Makassar, "
                       "Europe/Berlin, America/New_York, or UTC; "
                       "names are case-sensitive")
        self.sched.tz_name, self.sched.tz = name, tz

    def _parse_exceptions(self):
        found = set(self.sched.exceptions)
        while True:
            tok = self.next("a date after 'except'")
            for part in tok.text.split(","):
                if part == "":
                    continue
                found.add(self.parse_date(
                    Token(part, tok.pos + tok.text.index(part)),
                    "an exception date"))
            if not tok.text.endswith(","):
                break
        self.sched.exceptions = frozenset(found)

    def _parse_until(self, tok: Token):
        if "T" in tok.text:
            try:
                dt = datetime.fromisoformat(tok.text.replace("Z", "+00:00"))
            except ValueError:
                self.error(tok, f"'{tok.text}' is not a valid ISO "
                                f"datetime")
            if dt.tzinfo is None:
                self.error(tok, "an 'until' datetime must carry a UTC "
                                "offset", "write e.g. "
                                "until 2026-12-31T23:59:00+08:00, or use "
                                "a plain date for end-of-day in the "
                                "schedule zone")
            if not MIN_YEAR <= dt.year <= MAX_YEAR:
                self.error(tok, f"year must be between {MIN_YEAR} and "
                                f"{MAX_YEAR}")
            self.sched.until_dt = dt.astimezone(timezone.utc)
        else:
            self.sched.until_date = self.parse_date(tok, "an 'until' date")

    def _parse_policy(self, tok: Token):
        key, _, value = tok.text.partition("=")
        key, value = key.lower(), value.lower()
        options = {"gap": GAP_POLICIES, "overlap": OVERLAP_POLICIES,
                   "short": SHORT_POLICIES, "short-month": SHORT_POLICIES,
                   "leap": LEAP_POLICIES}
        if key not in options:
            self.error(tok, f"unknown policy '{key}='",
                       "policies are gap=, overlap=, short= and leap=")
        if value not in options[key]:
            self.error(tok, f"{key}= must be one of "
                            f"{'|'.join(options[key])}, got '{value}'")
        attr = "short" if key.startswith("short") else key
        self.mark_seen(attr, tok)
        setattr(self.sched, attr, value)

    def _validate(self):
        s = self.sched
        end = len(self.source.rstrip())
        if "at" not in self.seen:
            raise ParseError("no time given", end,
                             "add e.g. 'at 09:00'; ExactWhen never "
                             "guesses a time of day")
        if "timezone" not in self.seen:
            raise ParseError("no time zone given", end,
                             "add an IANA zone like Asia/Makassar or "
                             "UTC; ExactWhen never guesses a zone")
        if s.interval > 1 and s.starting is None:
            tok = self.interval_token
            raise ParseError(
                f"'every {s.interval} ...' needs an anchor date", tok.pos,
                "add 'starting YYYY-MM-DD'; without an anchor, which "
                "weeks/months count is ambiguous")
        if s.starting and s.until_date and s.until_date < s.starting:
            raise ParseError("'until' date is before 'starting' date",
                             self.seen["until"].pos)
        if "leap" in self.seen and (s.year_month, s.year_day) != (2, 29):
            raise ParseError("leap= only applies to 'yearly on Feb 29'",
                             self.seen["leap"].pos)
        if "short" in self.seen and not (
                s.freq == "monthly" and isinstance(s.month_day, int)
                and s.month_day > 28):
            raise ParseError("short= only applies to 'monthly on day "
                             "29/30/31'", self.seen["short"].pos)


def parse(source: str) -> Schedule:
    """Parse a schedule expression or raise ParseError with a position."""
    if not isinstance(source, str):
        raise ParseError(
            f"schedule must be text, got {type(source).__name__}", 0)
    return _Parser(source).parse()
