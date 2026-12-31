"""Download the newest Umucyo open data for the weekly update.

Two public sources, no login:
  history   the full 2016-today record as CSV, refreshed about once a month by the Open
            Contracting registry (about 370 MB)
  months    Umucyo's own monthly JSON files, for the weeks after that snapshot

Files go to src/data/weekly/raw/ (git-ignored), never next to the original raw data. They
can contain contact details, so they are never committed or published.

    python -m ihuza.pipeline.fetch_umucyo

Source: Rwanda Public Procurement Authority, Umucyo OCDS open data, CC BY-NC-SA 4.0.
"""
from __future__ import annotations

import os
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[3]
DATA = Path(os.environ.get("IHUZA_DATA", ROOT / "src" / "data" / "weekly"))
RAW = DATA / "raw"
MONTHS = RAW / "months"
HISTORY = RAW / "history.csv.tar.gz"
HISTORY_URL = ("https://data.open-contracting.org/en/publication/145/download"
               "?name=full.csv.tar.gz")
PORTAL = "https://ocds.umucyo.gov.rw/opendata/api/v1/ui/data_set/"
TRIES = 4


def _get(url: str, dest: Path, params: dict | None = None) -> None:
    """Download to a .part file, then rename, so a broken download is never used."""
    part = dest.with_name(dest.name + ".part")
    for n in range(1, TRIES + 1):
        try:
            with requests.get(url, params=params, stream=True, timeout=(30, 180)) as r:
                r.raise_for_status()
                size = 0
                with open(part, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        size += f.write(chunk)
                expected = int(r.headers.get("Content-Length") or 0)
                if expected and size < expected:
                    raise OSError(f"incomplete: {size:,} of {expected:,} bytes")
            os.replace(part, dest)
            return
        except (requests.RequestException, OSError) as e:
            print(f"  {dest.name}: attempt {n} failed ({type(e).__name__}: {e})", flush=True)
            if n == TRIES:
                raise
            time.sleep(10 * n)


def fetch_history() -> date:
    """Get the history unless the same file is already here. Returns its snapshot date."""
    with requests.get(HISTORY_URL, stream=True, timeout=(30, 180)) as r:
        r.raise_for_status()
        size = int(r.headers.get("Content-Length") or 0)
        made = r.headers.get("Last-Modified")
    if not (HISTORY.exists() and size and HISTORY.stat().st_size == size):
        _get(HISTORY_URL, HISTORY)
    snap = parsedate_to_datetime(made).date() if made else date(date.today().year, 1, 1)
    print(f"  history: {HISTORY.stat().st_size / 1e6:.0f} MB, snapshot of {snap}", flush=True)
    return snap


def months_since(snapshot: date, today: date) -> list[tuple[int, int]]:
    """Every month from the one before the snapshot (it may have been incomplete) to today."""
    y, m = (snapshot.year, snapshot.month - 1) if snapshot.month > 1 else (snapshot.year - 1, 12)
    out = []
    while (y, m) <= (today.year, today.month):
        out.append((y, m))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def pick_files(listing: dict, months: list[tuple[int, int]]) -> list[tuple[int, str]]:
    """(year, file name) of the JSON files Umucyo offers for those months."""
    out = []
    for y, m in months:
        out += [(y, f) for f in listing.get(str(y), [])
                if f.startswith(f"{m:02d}-") and f.endswith("-json.zip")]
    return out


def fetch_months(snapshot: date, today: date) -> list[Path]:
    r = requests.get(PORTAL + "available_datasets", timeout=60)
    r.raise_for_status()
    files = pick_files(r.json()["datasets"], months_since(snapshot, today))
    if not files:
        raise RuntimeError("Umucyo lists no monthly file after the history snapshot")
    MONTHS.mkdir(parents=True, exist_ok=True)
    wanted = {f"{y}-{f}" for y, f in files}
    for old in MONTHS.glob("*-json.zip"):       # months now covered by the history
        if old.name not in wanted:
            old.unlink()

    def one(item):
        y, f = item
        dest = MONTHS / f"{y}-{f}"
        t = time.time()
        _get(PORTAL + "download", dest, {"year": y, "month_file": f})
        if not zipfile.is_zipfile(dest):
            dest.unlink()
            raise RuntimeError(f"{f} from Umucyo is not a zip file")
        print(f"  {dest.name}: {dest.stat().st_size / 1e6:.1f} MB in {time.time() - t:.0f}s",
              flush=True)
        return dest

    with ThreadPoolExecutor(3) as pool:
        return list(pool.map(one, files))


def main() -> int:
    RAW.mkdir(parents=True, exist_ok=True)
    snap = fetch_history()
    fetch_months(snap, datetime.now(timezone.utc).date())
    return 0


if __name__ == "__main__":
    sys.exit(main())
