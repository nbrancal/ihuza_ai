"""Coloured labels in the chat answers: right colour, right words, right day counts."""
from datetime import date

from ihuza.dashboard.labels import badge, tender_badges, tender_counts, tender_state, tokens

TODAY = date(2026, 12, 10)


def tender(status, deadline=None):
    return {"status": status, "deadline": deadline, "published": "2026-11-01"}


def test_open_tender_is_green_with_days_left():
    out = tender_badges(tender("open", "2026-12-30"), TODAY)
    assert ":green-badge[:material/lock_open: Open]" in out
    assert "Deadline 30 Dec 2026 · 20 days left" in out


def test_closing_soon_is_orange_from_seven_days():
    assert tender_state(tender("open", "2026-12-18"), TODAY) == "open"
    assert tender_state(tender("open", "2026-12-17"), TODAY) == "closing"
    assert "1 day left" in tender_badges(tender("open", "2026-12-11"), TODAY)
    out = tender_badges(tender("open", "2026-12-10"), TODAY)
    assert ":orange-badge[" in out and "closes today" in out


def test_finished_tenders_never_look_open():
    for status, color in [("awarded", "blue"), ("cancelled", "gray"),
                          ("no award published", "violet"),
                          ("deadline passed, no award published", "red")]:
        out = tender_badges(tender(status, "2026-12-30"), TODAY)
        assert out.startswith(f":{color}-badge[")
        assert "left" not in out and "green" not in out and "orange" not in out


def test_missing_dates_and_counts():
    assert "Deadline" not in tender_badges(tender("awarded"), TODAY)
    out = tender_counts([tender("awarded"), tender("awarded"), tender("open", "2026-12-30")], TODAY)
    assert out.index("1 open") < out.index("2 awarded")


def test_typing_keeps_badges_whole():
    text = "by X " + badge("green", "Closed [now] today", "lock") + " end."
    parts = tokens(text)
    assert "".join(parts) == text
    assert ":green-badge[:material/lock: Closed now today]" in parts
