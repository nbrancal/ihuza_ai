"""Build the product list the dashboard suggests while a user types.

Reads the processed tender items (goods tenders, UNSPSC product titles) and writes
src/artifacts/products.json: short general product words first (e.g. "Bananas", "Milk"),
then clean product names bought in at least MIN_TENDERS tenders, most common first. A general
word gives a broad search; a full catalogue name ("Green Bananas") a narrow one.
Only product titles are read; no names of people or contact details.

    python -m ihuza.pipeline.make_products
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
ITEMS = ROOT / "src" / "data" / "processed" / "items.parquet"
OUT = ROOT / "src" / "artifacts" / "products.json"
MIN_TENDERS = 3
MAX_LEN = 60

# free-text titles that slipped into the classification field ("50203202 it's name is ...",
# "Milk (Box with 12 pieces ...)", long menus): keep only clean catalogue-style names
_BAD = re.compile(r"\d|it's name|[()\[\];:]|\bsupply of\b", re.I)


def clean(title: str) -> str | None:
    t = " ".join(str(title).split()).strip(" .,-")
    if not t or len(t) > MAX_LEN or _BAD.search(t):
        return None
    return t[0].upper() + t[1:]


# words that are not products on their own
STOP = {"and", "or", "for", "with", "of", "the", "products", "product", "services", "service",
        "supplies", "supply", "equipment", "accessories", "parts", "materials", "items", "other",
        "kits", "sets", "type", "types", "general", "related", "systems", "system", "units",
        "unit", "devices", "device", "maintenance", "repair", "fresh", "raw", "organic", "green",
        "baby", "non", "used", "new", "small", "large", "domestic", "manual", "portable"}
MIN_WORD_NAMES = 3


def general_words(names: list[str]) -> list[str]:
    """Words that appear in at least MIN_WORD_NAMES product names, most frequent first."""
    count: dict[str, int] = {}
    for n in names:
        for w in set(re.findall(r"[a-z]{4,}", n.lower())):
            if w not in STOP:
                count[w] = count.get(w, 0) + 1
    keep = [w for w, c in sorted(count.items(), key=lambda kv: (-kv[1], kv[0]))
            if c >= MIN_WORD_NAMES]
    return [w.capitalize() for w in keep]


def build(path: Path = ITEMS) -> list[str]:
    items = pd.read_parquet(path, columns=["ocid", "title"]).dropna()
    items["name"] = items.title.map(clean)
    items = items.dropna(subset=["name"])
    # one spelling per product, case-insensitive
    items["key"] = items.name.str.lower()
    counts = items.groupby("key").agg(name=("name", lambda s: s.mode().iat[0]),
                                      n=("ocid", "nunique"))
    counts = counts[counts.n >= MIN_TENDERS].sort_values(["n", "name"], ascending=[False, True])
    names = counts.name.tolist()
    lower = {n.lower() for n in names}
    words = [w for w in general_words(names) if w.lower() not in lower]
    return words + names


def main():
    names = build()
    OUT.write_text(json.dumps(names, ensure_ascii=False, indent=0), encoding="utf-8")
    print(f"{len(names):,} product names -> {OUT}")


if __name__ == "__main__":
    main()
