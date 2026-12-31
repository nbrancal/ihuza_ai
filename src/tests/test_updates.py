"""The weekly update: cleaning, the publishing rule, and how the app takes a new version.
No test goes online; downloads are served from a local folder."""
import hashlib
import http.server
import json
import threading
from datetime import date
from functools import partial

import pandas as pd
import pytest

from ihuza import updates
from ihuza.pipeline import clean_umucyo as cu
from ihuza.pipeline import fetch_umucyo as fu
from ihuza.pipeline.update_model import decide, split


# ---------------------------------------------------------------- download
def test_months_run_across_new_year():
    assert fu.months_since(date(2026, 12, 3), date(2027, 1, 4)) == [
        (2026, 11), (2026, 12), (2027, 1)]
    assert fu.months_since(date(2027, 1, 3), date(2027, 1, 4)) == [(2026, 12), (2027, 1)]


def test_only_json_files_umucyo_offers_are_picked():
    listing = {"2026": ["12-December-csv.zip", "12-December-json.zip", "json"], "2027": []}
    assert fu.pick_files(listing, [(2026, 12), (2027, 1)]) == [(2026, "12-December-json.zip")]


# ---------------------------------------------------------------- cleaning
RELEASE = {
    "ocid": "T1", "id": "T1-1", "date": "2027-01-05T10:00:00Z",
    "buyer": {"id": "B1", "name": "Buyer"},
    "tender": {"description": "Supply of maize", "mainProcurementCategory": "goods",
               "status": "active", "tenderPeriod": {"startDate": "2027-01-05T00:00:00Z"},
               "items": [{"description": "maize", "unit": {"name": "Maize"},
                          "classification": {"id": "50221101"}}],
               "tenderers": [{"id": "S1", "name": "Firm Ltd"}]},
    "awards": [{"suppliers": [{"id": "S1", "name": "Firm Ltd"}]}],
    "parties": [{"id": "S1", "roles": ["supplier"], "address": {"locality": "RWA"},
                 "contactPoint": {"name": "Somebody", "telephone": "0788123456",
                                  "email": "someone@example.com"}}]}


def test_contact_details_are_never_read():
    out = json.dumps([cu.main_row(RELEASE), cu.child_rows(RELEASE)])
    assert not cu.has_contact(out) and "Somebody" not in out
    assert cu.child_rows(RELEASE)["awards_suppliers"][0]["id"] == "S1"


@pytest.mark.parametrize("text", ["call 0788123456", "call +250 788 123 456",
                                  "write to a.b@example.co.rw now"])
def test_contact_details_typed_in_a_tender_are_removed(text):
    assert cu.has_contact(text) and not cu.has_contact(cu.scrub(text))


def test_product_and_tender_numbers_are_kept():
    text = "toner 05A, code 50221101, lot 000001/G/NCB/2026/2027"
    assert cu.scrub(text) == text


def test_newest_value_wins_and_old_records_change_nothing():
    main = pd.DataFrame([{"ocid": "T1", "date": "2027-01-01", "tender_status": "active",
                          "buyer_name": "Buyer"}]).reindex(columns=cu.MAIN_COLS)
    out = cu.merge_main(main, [
        {"ocid": "T1", "date": "2027-01-09", "tender_status": "complete"},
        {"ocid": "T1", "date": "2026-12-01", "tender_status": "planned"},
        {"ocid": "T2", "date": "2027-01-02", "tender_status": "active"}]).set_index("ocid")
    assert out.tender_status.to_dict() == {"T1": "complete", "T2": "active"}
    assert out.buyer_name["T1"] == "Buyer"


# ---------------------------------------------------------------- test and rule
def test_the_test_tenders_are_never_in_the_training_part():
    n = 3000
    t = pd.DataFrame({"ocid": [f"T{i}" for i in range(n)], "tender_tenderPeriod_startDate":
                      pd.date_range("2024-01-01", "2026-12-20", periods=n, tz="UTC")
                      .strftime("%Y-%m-%dT%H:%M:%SZ")})
    before, test, fit, cut = split(t, set(t.ocid))
    assert len(test) >= 200 and not test & set(before.ocid)
    assert fit and fit <= set(before.ocid) and before.iloc[-1, 1] < cut


def rule(hit, mrr):
    return decide({"full": {"Hit@5": [hit, hit - .03, hit + .03], "MRR": mrr}})[0]


def test_a_worse_model_is_refused():
    assert rule(0.03, [0.02, 0.01, 0.03])
    assert rule(-0.01, [0.0, -0.01, 0.01])            # within normal variation
    assert not rule(-0.05, [0.0, -0.01, 0.01])        # finds clearly fewer winners
    assert not rule(0.0, [-0.05, -0.08, -0.02])       # ranks them clearly lower


# ---------------------------------------------------------------- the app takes a version
@pytest.fixture
def server(tmp_path, monkeypatch):
    """A local release server; publish(version) puts a version on it."""
    www = tmp_path / "download"
    (www / "data-latest").mkdir(parents=True)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(www))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    home = f"http://127.0.0.1:{srv.server_port}/"
    monkeypatch.setenv("IHUZA_UPDATES_URL", home + "data-latest/manifest.json")
    monkeypatch.setattr(updates, "STORE", tmp_path / "store")

    def publish(version, /, **changes):
        folder = www / f"data-{version}"
        folder.mkdir()
        files = {}
        for name in updates.FILES:
            data = f"{name} {version}".encode()
            (folder / name).write_bytes(data)
            files[name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        m = {"schema": updates.SCHEMA, "version": version, "files": files,
             "base_url": f"{home}data-{version}/"} | changes
        (www / "data-latest" / "manifest.json").write_text(json.dumps(m))
        return folder

    yield publish
    srv.shutdown()


def test_a_new_version_is_downloaded_once_and_two_are_kept(server):
    for v in ("20270104-0323", "20270111-0323", "20270118-0323"):
        server(v)
        assert updates.latest().name == v
        assert updates.latest(have=v) is None
    assert updates.saved().name == "20270118-0323"
    assert len(list(updates.STORE.glob("[0-9]*-*"))) == 2


def test_a_damaged_download_is_refused(server):
    server("20270104-0323")
    good = updates.latest()
    folder = server("20270111-0323")
    (folder / "ihuza.db").write_bytes(b"x" * (folder / "ihuza.db").stat().st_size)
    assert updates.latest(have=good.name) is None
    assert updates.saved() == good


@pytest.mark.parametrize("change", [{"base_url": "https://example.com/data/"}, {"schema": 99},
                                    {"version": "../../evil"}, {"files": {}}])
def test_a_version_from_elsewhere_or_unreadable_is_refused(server, change):
    server("20270104-0323", **change)
    assert updates.latest() is None


def test_no_internet_is_not_an_error(monkeypatch, tmp_path):
    monkeypatch.setenv("IHUZA_UPDATES_URL", "http://127.0.0.1:9/data-latest/manifest.json")
    monkeypatch.setattr(updates, "STORE", tmp_path)
    assert updates.latest() is None and updates.saved() is None


def test_the_running_app_switches_between_requests(client):
    from ihuza.api.main import _active, state, switch_if_ready
    old = state["manifest"]
    try:
        state["next"] = {"manifest": {"data_through": "2027-01-09"}}
        _active["n"] += 1                            # somebody is being answered: wait
        switch_if_ready()
        assert state["manifest"] == old
        _active["n"] -= 1
        assert client.get("/version").json()["data_through"] == "2027-01-09"
        assert "next" not in state
    finally:
        state["manifest"] = old


def test_recent_tenders_and_the_old_address_answer_the_same(client):
    a, b = (client.get(f"/tenders/{x}", params={"limit": 5}).json() for x in ("recent", "2026"))
    assert a == b and len(a) == 5
