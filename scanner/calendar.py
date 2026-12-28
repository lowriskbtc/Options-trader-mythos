"""NYSE trading days and hours, so holidays count as closed.

Full-day closures and 1 PM early closes for 2026 and 2027, from the NYSE holiday schedule.
Add the next year's dates here before it starts. A year with no entries is treated as weekdays only.
"""
import datetime as dt

HOLIDAYS = {
    # 2026
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03",
    "2026-09-07", "2026-11-26", "2026-12-25",
    # 2027
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05",
    "2027-09-06", "2027-11-25", "2027-12-24",
}
EARLY_CLOSE = {"2026-11-27", "2026-12-24", "2027-11-26"}      # 1:00 PM ET


def trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS


def close_time(d: dt.date) -> dt.time:
    return dt.time(13, 0) if d.isoformat() in EARLY_CLOSE else dt.time(16, 0)


def market_open(now: dt.datetime) -> bool:
    """Regular session (Eastern time), with 5 minutes for option quotes to settle after the open."""
    return trading_day(now.date()) and dt.time(9, 35) <= now.time() < close_time(now.date())


def next_trading_day(d: dt.date) -> dt.date:
    d += dt.timedelta(days=1)
    while not trading_day(d):
        d += dt.timedelta(days=1)
    return d
