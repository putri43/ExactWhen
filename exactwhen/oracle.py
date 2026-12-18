"""Brute-force oracle: scan UTC minute by minute, keep matching instants.

This is deliberately the dumbest correct implementation we could write. It
shares the parser and the calendar predicate with the engine, but none of
the generation logic: no period stepping, no fold arithmetic. DST gaps are
detected by watching local time jump forward over the scheduled wall time;
overlaps fall out naturally because the scan visits both copies of the
repeated hour. `--verify` diffs the fast engine against this oracle.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

from .parser import Schedule

UTC = timezone.utc
MAX_SCAN_MINUTES = 6_000_000     # ~11.4 years of minutes


class OracleTooLarge(Exception):
    pass


def oracle_occurrences(sched: Schedule, after: datetime,
                       end: datetime, inclusive: bool = False) -> list:
    """All occurrence instants (aware, schedule zone) in (after, end].

    With a count and a starting date the scan begins at the starting date
    so the count is consumed exactly as the engine consumes it; that is
    why the scan is capped and --verify refuses absurd windows instead of
    running forever.
    """
    after_utc, end_utc = after.astimezone(UTC), end.astimezone(UTC)
    # Start early enough to witness a DST transition whose shifted
    # occurrence lands after `after`, and to consume a count from the
    # sequence start.
    scan_start = after_utc - timedelta(days=2)
    if sched.starting is not None and sched.count is not None:
        anchor = datetime.combine(sched.starting, time.min,
                                  tzinfo=UTC) - timedelta(days=2)
        scan_start = min(scan_start, anchor)
    minutes = int((end_utc - scan_start).total_seconds() // 60) + 1
    if minutes > MAX_SCAN_MINUTES:
        raise OracleTooLarge(
            f"verify window needs {minutes:,} minute-steps; the cap is "
            f"{MAX_SCAN_MINUTES:,} (about 11 years). Shrink --verify-days "
            f"or move 'starting' closer.")

    # Align the scan to the schedule's seconds so HH:MM:SS can match.
    t = scan_start.replace(second=sched.second, microsecond=0)
    if t < scan_start:
        t += timedelta(minutes=1)
    wall = time(sched.hour, sched.minute, sched.second)

    found: list[datetime] = []       # UTC instants, in scan order
    prev_local_naive = None
    while t <= end_utc:
        local = t.astimezone(sched.tz)
        local_naive = local.replace(tzinfo=None)
        if prev_local_naive is not None and sched.gap != "skip":
            # Did local time jump forward over a scheduled wall time?
            jump = local_naive - prev_local_naive
            if jump > timedelta(minutes=1):
                gap_start = prev_local_naive + timedelta(minutes=1)
                # The scheduled wall datetime inside [gap_start, local).
                candidate = datetime.combine(gap_start.date(), wall)
                if candidate < gap_start:
                    candidate += timedelta(days=1)
                if gap_start <= candidate < local_naive and \
                        sched.matches_date(candidate.date()):
                    if sched.gap == "end":
                        found.append(t)
                    else:  # shift: keep distance past the gap start
                        found.append(t + (candidate - gap_start))
        if local_naive.time() == wall and \
                sched.matches_date(local_naive.date()):
            # Overlap policy: in a repeated hour, fold distinguishes the
            # two copies. Outside it, fold is always 0.
            twin = local_naive.replace(tzinfo=sched.tz,
                                       fold=1 - local.fold)
            ambiguous = twin.astimezone(UTC) != t and \
                twin.astimezone(UTC).astimezone(sched.tz).replace(
                    tzinfo=None) == local_naive
            if not ambiguous or sched.overlap == "both" or \
                    (sched.overlap == "first" and local.fold == 0) or \
                    (sched.overlap == "second" and local.fold == 1):
                found.append(t)
        prev_local_naive = local_naive
        t += timedelta(minutes=1)

    # Apply sequence rules in instant order, exactly as documented:
    # count from the sequence start when 'starting' is given, otherwise
    # from the first occurrence after `after`; until is inclusive.
    found = sorted(set(found))
    out = []
    produced = 0
    for instant_utc in found:
        if sched.until_dt is not None and instant_utc > sched.until_dt:
            break
        is_after = instant_utc > after_utc or \
            (inclusive and instant_utc == after_utc)
        if sched.starting is not None or is_after:
            produced += 1
            if sched.count is not None and produced > sched.count:
                break
        if is_after and instant_utc <= end_utc:
            out.append(instant_utc.astimezone(sched.tz))
    return out
