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
LEAGUE_NAME = "Tipsport extraliga"
AUTHORITY_NAME = "Asociace profesionálních klubů ledního hokeje"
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


def option_values(page: str, label: str) -> list[str]:
    """Possible filter values behind a visible label, whatever markup is used.

    Covers <option>, <input> + <label>, data-* attributes, links carrying the
    filter in their URL and JSON inside scripts. Callers verify each candidate.
    """
    found: list[str] = []
    tags = re.compile(r"<[a-zA-Z][^>]*>")
    attr = re.compile(r"""\b(value|data-[\w-]+|for|href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
    text = unescape(page)
    name = r"\s+".join(map(re.escape, label.split()))

    for m in re.finditer(name, text, re.I):
        # The label must be the whole text, not a part of a longer name
        if not re.match(r"\s*[<\"']", text[m.end():]) or not re.search(r"[>\"']\s*$", text[:m.start()]):
            continue
        # The nearest tags before the label, closest first
        for tag in reversed(tags.findall(text[max(0, m.start() - 600):m.start()])[-3:]):
            for key, *vals in attr.findall(tag):
                val = "".join(vals)
                if key == "for":
                    target = re.search(rf"""<input[^>]*\bid=["']{re.escape(val)}["'][^>]*>""", text)
                    val = "".join(re.findall(r"""\bvalue=["']([^"']*)""", target.group(0))) if target else ""
                elif key == "href":
                    val = "".join(re.findall(r"filter(?:\[|%5B)league(?:\]|%5D)=([\w-]+)", val)[:1])
                found.append(val)
        # JSON: {"league_1": "Label"} or {"value": "league_1", "label": "Label"}
        before = text[max(0, m.start() - 120):m.start()]
        found += re.findall(r"""["']([\w-]+)["']\s*:\s*["']$""", before)
        found += re.findall(r"""["'](?:id|value|key)["']\s*:\s*["']?([\w-]+)["']?\s*,[^{}]*$""", before)

    ok = [v for v in dict.fromkeys(found) if re.fullmatch(r"[\w-]*\d[\w-]*", v)]
    return sorted(ok, key=lambda v: not v.startswith("league_"))[:5]


def show_markup(page: str, label: str) -> None:
    """Print the HTML around a label so that a failed lookup can be fixed from the log."""
    spots = [m.start() for m in re.finditer(re.escape(label), unescape(page), re.I)]
    print(f"Page: {len(page)} chars, {label!r} found {len(spots)}x")
    for pos in spots[:3]:
        print("  ...", repr(unescape(page)[max(0, pos - 300):pos + 80]))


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
    page = fetch("/seznam-zapasu", base).decode("utf-8", "replace")

    # By competition first, then by the association that runs it (a small export
    # from which normalize() keeps only ELH). Exporting everything gets a 503.
    attempts = [("filter[league]", v) for v in option_values(page, LEAGUE_NAME)]
    attempts += [("filter[managingAuthorities]", v) for v in option_values(page, AUTHORITY_NAME)
                 if not v.startswith("league_")]
    print(f"Filters to try for {season_name(year)}: {attempts}")

    fresh = b""
    for key, value in attempts:
        params = base | {"filter[teamType]": "all", "filter[direction]": "ASC", key: value}
        try:
            raw = fetch("/admin/schedule/dashboard/export", params)
        except subprocess.CalledProcessError as e:
            print(f"  {key}={value}: curl failed ({e.returncode})")
            continue
        fresh = normalize(raw)
        print(f"  {key}={value}: {len(rows(raw))} games, {LEAGUE_CODE}: {len(rows(fresh))}")
        if rows(fresh):
            return fresh

    show_markup(page, LEAGUE_NAME)
    show_markup(page, AUTHORITY_NAME)
    print("Any league ids on the page:", sorted(set(re.findall(r"league_\d+", page)))[:80])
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
