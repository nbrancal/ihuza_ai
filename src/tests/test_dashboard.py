"""Every page of the dashboard opens without an error, with and without a data update."""
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "ihuza" / "dashboard" / "streamlit_app.py"
PAGES = ("overview", "buyers", "opportunities", "suppliers", "model", "feedback")
HIT = {"Hit@5": 0.3}
UPDATE = {"version": "20270104-0323", "data_through": "2027-01-03", "model_updated": True,
          "model_check": {"cut": "2026-09-01", "n_tenders": 300,
                          "full": {"new": HIT, "current": HIT},
                          "short": {"new": HIT, "current": HIT}}}


@pytest.mark.parametrize("manifest", [{}, UPDATE, UPDATE | {"model_updated": False}],
                         ids=["committed", "update", "update-kept-model"])
def test_every_page_opens(client, monkeypatch, manifest):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from ihuza.api.main import state
    from ihuza.dashboard.client import IhuzaClient
    monkeypatch.setitem(state, "manifest", manifest)
    # the test API instance, instead of loading the model again
    monkeypatch.setattr(IhuzaClient, "__init__", lambda self: self.__dict__.update(
        base_url="", mode="test", timeout=30, _tc=client))
    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert len(at.sidebar.radio[0].options) == len(PAGES)
    for page in PAGES:
        at.sidebar.radio[0].set_value(page).run()
        assert not at.exception, (page, at.exception[0].message)
        shown = [c.value for c in at.sidebar.caption]
        assert ("Data updated to 3 Jan 2027" in shown) == bool(manifest)
        if page == "opportunities":             # users must see how fresh the tenders are
            note = " ".join(i.value for i in at.info)
            assert "For newer tenders, check [Umucyo]" in note
            assert ("Tenders up to 3 Jan 2027" in note) == bool(manifest)
