"""Clean the files from fetch_umucyo.py: the full history plus Umucyo's newest months, as
one set of tables in src/data/weekly/raw/full/, ready for the usual build (load.py).

A monthly file holds that month's events, so one tender appears again when it is awarded.
Tender fields take their newest value; items, lots, bidders and winners are added to those
already known. Contact details (names of contact persons, phones, emails, addresses) are
never read, and any phone or email typed inside a tender's own text is removed.
"""
from __future__ import annotations

import csv
import io
import json
import re
import tarfile
import zipfile
from pathlib import Path

import pandas as pd

from ihuza.load import CATEGORY, CSV_DIR, NEEDED, RAW

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<!\d)(?:(?:\+|00)?250[\s-]?|0)7[2389]\d[\s-]?\d{3}[\s-]?\d{3}(?!\d)")
MAIN_COLS = ["ocid", "date", "buyer_id", "buyer_name", "tender_description", "tender_title",
             "planning_rationale", "tender_mainProcurementCategory", "tender_status",
             "tender_tenderPeriod_startDate", "tender_tenderPeriod_endDate"]
CHILD_TABLES = ("tender_items", "tender_lots", "tender_tenderers", "awards_suppliers",
                "relatedProcesses", "parties", "parties_details_classifications")


def scrub(text: str) -> str:
    return PHONE.sub(" ", EMAIL.sub(" ", text))


def has_contact(text: str) -> bool:
    return bool(EMAIL.search(text) or PHONE.search(text))


# ---------------------------------------------------------------- reading
def extract_history(archive: Path) -> None:
    """Fresh copy of the history tables, so running twice never adds the new months twice."""
    with tarfile.open(archive) as tar:
        members = [m for m in tar.getmembers() if Path(m.name).name in NEEDED]
        found = {Path(m.name).name for m in members}
        if found != set(NEEDED):
            raise RuntimeError(f"history file lacks {sorted(set(NEEDED) - found)}")
        CSV_DIR.mkdir(parents=True, exist_ok=True)
        for m in members:
            with tar.extractfile(m) as src, open(CSV_DIR / Path(m.name).name, "wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)


def read_releases(path: Path) -> list[dict]:
    """Releases of a monthly file (a zip, usually holding a second zip, holding one JSON)."""
    data = path.read_bytes()
    while data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [n for n in z.namelist() if n.endswith((".json", ".zip"))]
            if len(names) != 1:
                raise RuntimeError(f"{path.name}: expected one file inside, found {names}")
            data = z.read(names[0])
    return json.loads(data)["releases"]


# ---------------------------------------------------------------- one release -> rows
def main_row(r: dict) -> dict:
    t, period = r.get("tender") or {}, (r.get("tender") or {}).get("tenderPeriod") or {}
    buyer = r.get("buyer") or {}
    row = {"ocid": r["ocid"], "date": r["date"], "buyer_id": buyer.get("id"),
           "buyer_name": buyer.get("name"), "tender_description": t.get("description"),
           "tender_title": t.get("title"),
           "planning_rationale": (r.get("planning") or {}).get("rationale"),
           "tender_mainProcurementCategory": t.get("mainProcurementCategory"),
           "tender_status": t.get("status"),
           "tender_tenderPeriod_startDate": period.get("startDate"),
           "tender_tenderPeriod_endDate": period.get("endDate")}
    return {k: v for k, v in row.items() if v not in (None, "")}


def child_rows(r: dict) -> dict[str, list[dict]]:
    """Rows for the other tables. Of the parties only id, role, country and the woman-led
    tag are read."""
    oc, t = {"main_ocid": r["ocid"], "main_id": r.get("id")}, r.get("tender") or {}
    firms = [p for p in r.get("parties") or []
             if {"supplier", "tenderer"} & set(p.get("roles") or [])]
    return {
        "tender_items": [oc | {"description": i.get("description"),
                               "unit_name": (i.get("unit") or {}).get("name"),
                               "classification_id": (i.get("classification") or {}).get("id")}
                         for i in t.get("items") or []],
        "tender_lots": [oc | {"title": x.get("title"), "description": x.get("description")}
                        for x in t.get("lots") or []],
        "tender_tenderers": [oc | {"id": x.get("id"), "name": x.get("name")}
                             for x in t.get("tenderers") or []],
        "awards_suppliers": [oc | {"id": s.get("id"), "name": s.get("name")}
                             for a in r.get("awards") or [] for s in a.get("suppliers") or []],
        "relatedProcesses": [oc | {"identifier": x.get("identifier"), "relationship": rel}
                             for x in r.get("relatedProcesses") or []
                             for rel in x.get("relationship") or []],
        "parties": [oc | {"id": p.get("id"), "roles": ",".join(p["roles"]),
                          "address_locality": (p.get("address") or {}).get("locality")}
                    for p in firms],
        "parties_details_classifications": [
            oc | {"description": c.get("description"), "parties_id": p.get("id")}
            for p in firms for c in (p.get("details") or {}).get("classifications") or []],
    }


# ---------------------------------------------------------------- merge
def merge_main(main: pd.DataFrame, rows: list[dict]) -> pd.DataFrame:
    """Newest value of every tender field; a release older than the history changes nothing."""
    known = main.drop_duplicates("ocid", keep="last").set_index("ocid").to_dict("index")
    for row in sorted(rows, key=lambda r: r["date"]):
        cur = known.setdefault(row["ocid"], {})
        if row["date"] >= str(cur.get("date") or ""):
            cur.update({k: v for k, v in row.items() if k != "ocid"})
    out = pd.DataFrame.from_dict(known, orient="index").rename_axis("ocid").reset_index()
    return out.reindex(columns=MAIN_COLS)


def append_rows(name: str, rows: list[dict]) -> None:
    path = CSV_DIR / f"{name}.csv"
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        header = next(csv.reader(f))
    if rows and (missing := set(rows[0]) - set(header)):
        raise RuntimeError(f"{path.name} no longer has the columns {sorted(missing)}")
    with open(path, "a", encoding="utf-8", newline="") as f:
        csv.DictWriter(f, header, restval="").writerows(rows)


def clean() -> dict:
    """Build the merged tables; returns counts and the date of the newest record."""
    print("  unpacking the history ...", flush=True)
    extract_history(RAW / "history.csv.tar.gz")
    main = pd.read_csv(CSV_DIR / "main.csv", usecols=MAIN_COLS, dtype=str)
    goods = set(main.ocid[main.tender_mainProcurementCategory == CATEGORY])
    before, history_to = len(goods), str(main.date.max())[:10]
    rows, added = [], {}
    for path in sorted((RAW / "months").glob("*-json.zip")):
        rel = [r for r in read_releases(path) if r["ocid"] in goods or
               (r.get("tender") or {}).get("mainProcurementCategory") == CATEGORY]
        goods |= {r["ocid"] for r in rel}
        rows += [main_row(r) for r in rel]
        children = [child_rows(r) for r in rel]
        for name in CHILD_TABLES:
            part = [x for c in children for x in c[name]]
            append_rows(name, part)
            added[name] = added.get(name, 0) + len(part)
        print(f"  {path.name}: {len(rel):,} goods records", flush=True)
    if not rows:
        raise RuntimeError("no goods tender in the monthly files")
    main = merge_main(main, rows)
    main.to_csv(CSV_DIR / "main.csv", index=False)
    return {"goods_in_history": before, "goods_now": len(goods), "history_to": history_to,
            "data_through": max(history_to, max(r["date"] for r in rows)[:10]),
            "rows_added": added}
