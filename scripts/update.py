#!/usr/bin/env python3
"""Download the current ELH season into seasons/<YYYY-YYYY>.csv.

The season is derived from today's date (it rolls over on 1 August), so every
new season gets its own file and the finished ones are never touched again.

Usage:
  update.py            refresh only if a game is in progress (or no file yet)
  update.py --force    always download
  update.py --file F   use a local CSV instead of downloading (for testing)
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SEASONS = ROOT / "seasons"
RESULT_RE = re.compile(r"^\d+:\d+(p|sn)?$")
ROLLOVER_MONTH = 8


def season_start_year(today: date) -> int:
    return today.year if today.month >= ROLLOVER_MONTH else today.year - 1


def season_name(year: int) -> str:
    return f"{year}-{year + 1}"


def rows(raw: bytes) -> list[tuple[datetime, str]]:
    """(start, status) of every game with a readable date."""
    out = []
    for line in raw.decode("windows-1250").splitlines()[1:]:
        cols = line.strip().split(";")
        if len(cols) < 9:
            continue
        try:
            out.append((datetime.strptime(f"{cols[1]} {cols[2]}", "%d.%m.%Y %H:%M"), cols[8].strip()))
        except ValueError:
            continue
    return out


def game_in_progress(raw: bytes, now: datetime) -> bool:
    """Started up to 24 h ago and no result yet."""
    return any(
        timedelta(0) <= now - start <= timedelta(days=1) and not RESULT_RE.match(status)
        for start, status in rows(raw)
    )


def download(year: int) -> bytes:
    query = urlencode({
        "filter[season]": year,
        "filter[managingAuthorities]": "all",
        "filter[region]": "all",
        "filter[team]": "all",
        "filter[timeShortcut]": "this-season",
        "filter[league]": "league_101",
        "filter[number]": "",
        "filter[stadium]": "all",
        "filter[state]": "",
        "filter[teamType]": "all",
        "filter[sort]": "",
        "filter[direction]": "ASC",
    })
    url = f"https://zapasy.ceskyhokej.cz/admin/schedule/dashboard/export?{query}"
    return subprocess.run(
        ["curl", "-fsS", "--max-time", "60", "--retry", "2", url],
        check=True, stdout=subprocess.PIPE,
    ).stdout


def problem(raw: bytes, year: int) -> str | None:
    """Why this download must not be saved, or None if it is fine."""
    if not raw.startswith(b"Den;Datum;"):
        return "response is not the expected CSV"
    games = rows(raw)
    if not games:
        return "no games (schedule not published yet?)"
    first, last = datetime(year, 7, 1), datetime(year + 1, 7, 1)
    if any(not first <= start < last for start, _ in games):
        return f"contains games outside season {season_name(year)}"
    return None


def write_index() -> None:
    names = sorted((p.stem for p in SEASONS.glob("????-????.csv")), reverse=True)
    index = {"current": names[0], "seasons": names}
    (SEASONS / "index.json").write_text(json.dumps(index, indent=2) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--file", type=Path)
    args = ap.parse_args()

    now = datetime.now(ZoneInfo("Europe/Prague")).replace(tzinfo=None)
    year = season_start_year(now.date())
    target = SEASONS / f"{season_name(year)}.csv"
    old = target.read_bytes() if target.exists() else None

    if old is not None and not (args.force or args.file or game_in_progress(old, now)):
        print("No game in progress, nothing to do")
        return 0

    fresh = args.file.read_bytes() if args.file else download(year)
    reason = problem(fresh, year)
    if reason:
        print(f"::warning::{target.name} not updated: {reason}")
        # Before the first schedule is published this is expected;
        # afterwards it means the source broke, so make the run fail.
        return 0 if old is None and "no games" in reason else 1
    if fresh == old:
        print("CSV unchanged")
        return 0

    target.write_bytes(fresh)
    write_index()
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    (ROOT / "last_updated.txt").write_text(stamp + "\n")
    print(f"Updated {target.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
