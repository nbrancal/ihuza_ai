"""Weekly update: clean the new data, retrain, test, and package what the app may load.

    1. Clean   history + Umucyo's newest months (clean_umucyo.py)
    2. Test    a candidate trained only on tenders published before a cut date, against the
               committed model, on the awarded tenders published since then. Neither model
               has seen those tenders.
    3. Decide  the rule below, fixed in advance, says whether the new model may be used
    4. Build   if it passed: the same recipe on every tender up to today. If not: the model
               in use stays, and only the tender list is refreshed.
    5. Package src/data/weekly/release/ with manifest.json (sizes and SHA-256 of each file)

The committed files in src/artifacts/ are only read, never changed: they are the fixed
yardstick and the fallback. Score weights and the blend share stay as chosen on 2024.

    python -m ihuza.pipeline.fetch_umucyo
    python -m ihuza.pipeline.update_model [--current DIR] [--base-url URL]

Exit codes: 0 = release/ is ready, 3 = Umucyo has nothing new, anything else = failed.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
os.environ.setdefault("IHUZA_DATA", str(ROOT / "src" / "data" / "weekly"))   # before ihuza.load

import joblib  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from ihuza import db, load, profiles  # noqa: E402
from ihuza.blend import FEATS, Blend, build_bm25  # noqa: E402
from ihuza.evaluate import make_eval_set  # noqa: E402
from ihuza.evidence import build_evidence  # noqa: E402
from ihuza.pipeline import clean_umucyo, make_products, train_blend  # noqa: E402
from ihuza.rank import IhuzaModel  # noqa: E402
from ihuza.updates import FILES, MODEL_FILES, SCHEMA  # noqa: E402

ART = ROOT / "src" / "artifacts"
START = "tender_tenderPeriod_startDate"
MAX_DROP = 0.02            # Hit@5 may be at most 2 points below the committed model
HOLDOUT_DAYS = (90, 120, 180, 270, 365)
MIN_TEST = 200             # awarded tenders wanted in the test
LIST_DAYS = 365            # the app lists tenders published in the last 12 months


class UpdateError(Exception):
    """The update must not be published; the app keeps what it has."""


def log(msg: str, t0=[time.time()]) -> None:  # noqa: B006
    print(f"[{time.time() - t0[0]:4.0f}s] {msg}", flush=True)


# ---------------------------------------------------------------- data
def build_tables(today: datetime) -> pd.DataFrame:
    """Processed tables (as load.build does), up to today and without contact details."""
    tenders, items = load.load_tenders(years=range(2018, today.year + 1),
                                       extra_cols=db.TENDER_COLS, return_items=True)
    tenders["tender_description"] = tenders.tender_description.fillna("")
    for df, col in ((tenders, "text"), (tenders, "tender_description"), (items, "t"),
                    (items, "title")):
        df[col] = df[col].fillna("").map(clean_umucyo.scrub)
    tenders = tenders[tenders[START].str[:10] <= today.strftime("%Y-%m-%d")]
    tenders = tenders.drop_duplicates("ocid").reset_index(drop=True)
    load.OUT.mkdir(parents=True, exist_ok=True)
    for name, df in (("tenders", tenders), ("items", items),
                     ("winners", load.load_pairs("awards_suppliers.csv", tenders.ocid)),
                     ("bidders", load.load_pairs("tender_tenderers.csv", tenders.ocid))):
        df.to_parquet(load.OUT / f"{name}.parquet", index=False)
    profiles.build_tables()
    return tenders


# ---------------------------------------------------------------- test
def split(tenders: pd.DataFrame, awarded: set) -> tuple[pd.DataFrame, set, set, str]:
    """(tenders before the cut, test ocids, ocids to fit the learned part on, cut date).
    The learned part is fitted on the awarded tenders of the year before the cut."""
    day = pd.to_datetime(tenders[START], utc=True)
    has = tenders.ocid.isin(awarded)
    for days in HOLDOUT_DAYS:
        cut = day.max().normalize() - timedelta(days=days)
        test = set(tenders.ocid[(day >= cut) & has])
        if len(test) >= MIN_TEST:
            break
    fit = set(tenders.ocid[(day < cut) & (day >= cut - timedelta(days=365)) & has])
    return tenders[day < cut], test, fit, str(cut.date())


def decide(diff: dict) -> tuple[bool, list[str]]:
    """The publishing rule. diff[request]["Hit@5" | "MRR"] = [new - current, low, high]."""
    why = []
    for req, d in diff.items():
        if d["Hit@5"][0] < -MAX_DROP:
            why.append(f"{req}: Hit@5 is {-d['Hit@5'][0] * 100:.1f} points lower")
        if d["MRR"][2] < 0:
            why.append(f"{req}: MRR is clearly lower")
    return not why, why


def score(prof, blend, weights, test, texts, short) -> tuple[dict, pd.DataFrame]:
    es = make_eval_set(prof, None, only=test, short=short)
    tx = train_blend.request_texts(es, texts, short)
    _, v3, keep = train_blend.served_scores(blend, prof, es, tx, weights)
    res, per = train_blend.metrics(v3, keep, es)
    return res["all"], per


def compare(tenders, texts, winners, bidders, weights) -> tuple[object, dict]:
    before, test, fit, cut = split(tenders, set(winners.ocid))
    base = joblib.load(ART / "ihuza_model.joblib")
    seen = test & set(base.prof.tender_ids)
    if seen:
        test -= seen                       # never test the current model on what it knows
    log(f"test: {len(test)} awarded tenders since {cut}; fitting on {len(fit)} from the "
        "year before")
    old = before[pd.to_datetime(before[START], utc=True)
                 < pd.Timestamp(cut, tz="UTC") - timedelta(days=365)]
    est, info = train_blend.train(texts, bidders, prof=profiles.build_profiles(0, old),
                                  year=None, only=fit)
    log(f"learned part fitted on {info['rows']:,} pairs")
    prof = profiles.build_profiles(0, before)
    if test & set(prof.tender_ids):
        raise UpdateError("a test tender is in the candidate's training data")
    models = {"current": (base.prof, joblib.load(ART / "blend.joblib")),
              "new": (prof, Blend(est, *build_bm25(prof, texts, bidders)))}
    out, diff = {"cut": cut, "n_tenders": len(test), "fit_tenders": len(fit),
                  "n_current": len(base.prof.tender_ids), **info}, {}
    for req, short in (("full", False), ("short", True)):
        r = {n: score(p, b, weights, test, texts, short) for n, (p, b) in models.items()}
        diff[req] = {m: train_blend.paired(r["new"][1][m], r["current"][1][m])
                     for m in ("Hit@5", "MRR")}
        out[req] = {"new": r["new"][0], "current": r["current"][0], "new_minus_current": diff[req]}
        log(f"{req:5s} text: real winner in top 5: new {r['new'][0]['Hit@5']:.1%}, current "
            f"{r['current'][0]['Hit@5']:.1%}")
    out["passed"], out["reasons"] = decide(diff)
    return est, out


# ---------------------------------------------------------------- build
def build_model(rel: Path, est, tenders, texts, bidders, meta, check, through) -> None:
    prof = profiles.slim(profiles.build_profiles(datetime.now(timezone.utc).year, tenders))
    sup, buy = load.read_table("suppliers").set_index("supplier_id"), load.read_table("buyers")
    # individuals' names stay out of the model file too, not only out of the app
    names = sup.display_name.where(sup.is_company.astype(bool), db.WITHHELD)
    weights = meta["weights"]
    model = IhuzaModel(prof, weights, supplier_names=names.to_dict(),
                       supplier_flags=sup[["is_company", "woman_led"]],
                       buyer_names=dict(zip(buy.buyer_id, buy.buyer_name)))
    joblib.dump(model, rel / "ihuza_model.joblib", compress=3)
    joblib.dump(Blend(est, *build_bm25(prof, texts, bidders)), rel / "blend.joblib", compress=3)
    dates = tenders.set_index("ocid")[START]
    joblib.dump(build_evidence(prof, tenders, bidders, dates), rel / "evidence.joblib", compress=3)
    (rel / "products.json").write_text(
        json.dumps(make_products.build(load.OUT / "items.parquet"), ensure_ascii=False, indent=0),
        encoding="utf-8")

    m = copy.deepcopy(meta)
    first = int(tenders.year.min())
    m.update({"built": datetime.now(timezone.utc).date().isoformat(),
              "trained_on": f"Umucyo OCDS goods tenders {first} to {through}",
              "data_years": f"{first}-{int(tenders.year.max())}",
              "trained_through": through, "weekly_check": check,
              "n_suppliers": len(prof.supplier_ids), "n_buyers": len(prof.buyer_ids)})
    m["blend"] = {**m["blend"], "trained_on": "awarded tenders of the 12 months before "
                  f"{check['cut']}, full texts + short requests",
                  "training_rows": {k: check[k] for k in ("rows", "winners")},
                  "lr_weights_standardised": dict(zip(FEATS, np.round(est[-1].coef_[0], 3)
                                                      .tolist()))}
    (rel / "metadata.json").write_text(json.dumps(m, indent=2, allow_nan=False),
                                       encoding="utf-8")


def check_release(rel: Path, n_tenders: int, n_before: int) -> dict:
    """Last look before publishing. Raises UpdateError if anything is off."""
    if n_tenders < n_before:
        raise UpdateError(f"only {n_tenders:,} tenders, fewer than the {n_before:,} in use")
    with db.connect(rel / "ihuza.db") as con:
        rows = db.all_open_tenders(con)
        for table in ("open_tenders", "suppliers", "buyers"):
            for row in con.execute(f"SELECT * FROM {table}"):
                if any(clean_umucyo.has_contact(v) for k, v in dict(row).items()
                       if isinstance(v, str) and not k.endswith(("_id", "_ids", "ocid"))):
                    raise UpdateError(f"a phone number or email is in {table}")
    if len(rows) < 300:
        raise UpdateError(f"only {len(rows)} recent tenders")
    for name in FILES:
        if not (rel / name).stat().st_size:
            raise UpdateError(f"{name} is empty")
    joblib.load(rel / "ihuza_model.joblib").rank_suppliers("office furniture", k=5)[4]
    count: dict[str, int] = {}
    for r in rows:
        count[r["status"]] = count.get(r["status"], 0) + 1
    return {"listed": len(rows), "by_status": count,
            "newest_tender": max((r["start_date"] or "")[:10] for r in rows)}


def write_manifest(rel: Path, info: dict, base_url: str, now: datetime) -> dict:
    files = {n: {"size": (rel / n).stat().st_size,
                 "sha256": hashlib.sha256((rel / n).read_bytes()).hexdigest()} for n in FILES}
    m = {"schema": SCHEMA, "version": now.strftime("%Y%m%d-%H%M"), "base_url": base_url,
         **info, "files": files}
    (rel / "manifest.json").write_text(json.dumps(m, indent=2, allow_nan=False),
                                       encoding="utf-8")
    return m


def summary(m: dict) -> str:
    c, t = m["model_check"], m["tenders"]
    s = t["by_status"]
    lines = [f"## Ihuza AI weekly update {m['version']}", "",
             f"- Newest Umucyo record: **{m['data_through']}**",
             f"- Tenders listed (last 12 months): **{t['listed']:,}**, {s.get('open', 0)} open, "
             f"{s.get('awarded', 0):,} awarded",
             f"- Model: **{'retrained' if m['model_updated'] else 'kept as it was'}** "
             f"({m['n_tenders']:,} tenders of history)", "",
             f"Test on {c['n_tenders']} tenders awarded since {c['cut']}, unseen by both models:",
             "", "| Request | Real winner in top 5: new | current | difference (95% interval) |",
             "|---|---|---|---|"]
    for req in ("full", "short"):
        d = c[req]["new_minus_current"]["Hit@5"]
        lines.append(f"| {req} text | {c[req]['new']['Hit@5']:.1%} | "
                     f"{c[req]['current']['Hit@5']:.1%} | {d[0] * 100:+.1f} points "
                     f"({d[1] * 100:+.1f} to {d[2] * 100:+.1f}) |")
    lines += ["", *(f"- Not used because {w}" for w in c["reasons"]), "",
              "Source: Rwanda Public Procurement Authority, Umucyo OCDS open data, "
              "CC BY-NC-SA 4.0."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--current", type=Path, default=ART,
                    help="folder of the version now in the app (default: the committed one)")
    ap.add_argument("--base-url", default="", help="where the release files will be served")
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    rel = load.DATA / "release"
    shutil.rmtree(rel, ignore_errors=True)
    rel.mkdir(parents=True)

    log("cleaning ...")
    data = clean_umucyo.clean()
    through = data["data_through"]
    used = a.current / "manifest.json"
    used = json.loads(used.read_text(encoding="utf-8")) if used.exists() else {}
    if used.get("data_through", "") >= through:
        log(f"nothing new: the newest record is still from {through}")
        return 3
    log(f"{data['goods_now'] - data['goods_in_history']:,} goods tenders newer than the history; "
        f"newest record {through}")
    tenders = build_tables(now)
    texts, bidders = tenders.set_index("ocid").text, load.read_table("bidders")
    meta = json.loads((ART / "metadata.json").read_text(encoding="utf-8"))
    log(f"{len(tenders):,} tenders cleaned")

    est, check = compare(tenders, texts, load.read_table("winners"), bidders, meta["weights"])
    if check["passed"]:
        log("new model accepted; training it on every tender ...")
        build_model(rel, est, tenders, texts, bidders, meta, check, through)
    else:
        log("new model NOT accepted (" + "; ".join(check["reasons"]) + "); keeping the current one")
        for name in MODEL_FILES:
            shutil.copy(a.current / name, rel / name)

    since = (now - timedelta(days=LIST_DAYS)).strftime("%Y-%m-%d")
    db.build_db(rel / "ihuza.db", tenders[tenders[START].str[:10] >= since])
    listed = check_release(rel, len(tenders), used.get("n_tenders", check["n_current"]))
    m = write_manifest(rel, {"data_through": through, "n_tenders": len(tenders),
                             "tenders": listed, "model_updated": check["passed"],
                             "model_check": check}, a.base_url, now)
    (rel / "summary.md").write_text(summary(m), encoding="utf-8")
    log(f"ready: {rel} ({sum(f['size'] for f in m['files'].values()) / 1e6:.0f} MB)")
    print(summary(m))
    return 0


if __name__ == "__main__":
    sys.exit(main())
