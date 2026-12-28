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
from html import unescape
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
SEASONS = ROOT / "seasons"
RESULT_RE = re.compile(r"^\d+:\d+(p|sn)?$")
ROLLOVER_MONTH = 8
SITE = "https://zapasy.ceskyhokej.cz"
LEAGUE_NAME = "tipsport extraliga"
LEAGUE_CODE = "ELH"
COLUMNS = ["Den", "Datum", "Začátek", "ZS", "Soutěž", "ČU", "Domácí", "Hosté", "Stav"]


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


def fetch(path: str, params: dict) -> bytes:
    return subprocess.run(
        ["curl", "-fsSL", "--max-time", "120", "--retry", "2", f"{SITE}{path}?{urlencode(params)}"],
        check=True, stdout=subprocess.PIPE,
    ).stdout


def find_league(page: str) -> str | None:
    """Value of the "Tipsport extraliga" option; the id differs between seasons."""
    for attrs, label in re.findall(r"<option\b([^>]*)>([^<]*)", page):
        value = re.search(r"""value=["']?(league_\d+)""", attrs)
        if value and " ".join(unescape(label).split()).lower() == LEAGUE_NAME:
            return value.group(1)
    return None


def normalize(raw: bytes) -> bytes:
    """Keep only ELH games and only the columns the frontend expects, in its order."""
    lines = raw.decode("windows-1250").splitlines(keepends=True)
    header = lines[0].strip().split(";") if lines else []
    if any(c not in header for c in COLUMNS):
        return raw  # not our CSV, problem() will report it
    pick = [header.index(c) for c in COLUMNS]
    league = header.index("Soutěž")
    out = []
    for n, line in enumerate(lines):
        body = line.rstrip("\r\n")
        cols = body.split(";")
        if len(cols) < len(header) or (n and cols[league].strip() != LEAGUE_CODE):
            continue
        out.append(";".join(cols[k] for k in pick) + line[len(body):])
    return "".join(out).encode("windows-1250")


def download(year: int) -> bytes:
    base = {"filter[season]": year, "filter[timeShortcut]": "this-season"}
    league = find_league(fetch("/seznam-zapasu", base).decode("utf-8", "replace"))
    print(f"League id for {season_name(year)}: {league}")

    export = "/admin/schedule/dashboard/export"
    common = base | {"filter[teamType]": "all", "filter[direction]": "ASC"}
    if league:
        fresh = normalize(fetch(export, common | {"filter[league]": league}))
        if rows(fresh):
            return fresh
    print("Falling back to the export of all competitions")
    raw = fetch(export, common | {"filter[league]": "all"})
    fresh = normalize(raw)
    print(f"All competitions: {len(rows(raw))} games, {LEAGUE_CODE}: {len(rows(fresh))}")
    return fresh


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

    fresh = normalize(args.file.read_bytes()) if args.file else download(year)
    reason = problem(fresh, year)
    if reason:
        print(f"::warning::{target.name} not updated: {reason}")
        # In August the schedule may not be published yet. Any later it means
        # something broke, so make the run fail visibly.
        return 0 if old is None and "no games" in reason and now.month == ROLLOVER_MONTH else 1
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
