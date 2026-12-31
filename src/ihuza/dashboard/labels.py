"""Coloured labels for the key facts in the chat answers (status, deadline, wins, activity).

One colour always means the same thing, and every label also carries words and an icon, so
nothing depends on colour alone. The shades are set in .streamlit/config.toml.

    green   open, won, evidence found        orange  closing soon (7 days or less)
    blue    awarded, latest activity         red     closed without a published award
    violet  no award published, woman-led    gray    cancelled, past dates
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone

SOON_DAYS = 7
_TOKENS = re.compile(r"(:[a-z]+-badge\[[^\]]*\]|\s+)")

# state: (colour, icon, label)
STATES = {
    "open": ("green", "lock_open", "Open"),
    "closing": ("orange", "alarm", "Closing soon"),
    "awarded": ("blue", "emoji_events", "Awarded"),
    "deadline passed, no award published": ("red", "lock", "Closed, no award published"),
    "no award published": ("violet", "hourglass_empty", "No award published"),
    "cancelled": ("gray", "cancel", "Cancelled"),
}


def badge(color: str, text, icon: str = "") -> str:
    """A Streamlit markdown badge. Brackets would end the badge early, so they are dropped."""
    text = re.sub(r"[\[\]]", "", str(text))
    return f":{color}-badge[{f':material/{icon}: ' if icon else ''}{text}]"


def tokens(text: str) -> list[str]:
    """Words and spaces to type one by one, keeping each badge whole so that its markup never
    shows half-typed."""
    return [t for t in _TOKENS.split(text) if t]


def nice_date(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b %Y}"


def _today() -> date:
    return datetime.now(timezone.utc).date()       # same clock as db.tender_status


def tender_state(x: dict, today: date | None = None) -> str:
    """The published status, with open tenders split into open and closing soon."""
    if x["status"] == "open" and x.get("deadline"):
        left = (date.fromisoformat(x["deadline"][:10]) - (today or _today())).days
        if left <= SOON_DAYS:
            return "closing"
    return x["status"]


def tender_badges(x: dict, today: date | None = None) -> str:
    """Status, then deadline (with the days left while it is open), then publication date."""
    today = today or _today()
    state = tender_state(x, today)
    color, icon, text = STATES.get(state, ("gray", "info", state))
    out = [badge(color, text, icon)]
    if x.get("deadline"):
        when = f"Deadline {nice_date(x['deadline'])}"
        if state in ("open", "closing"):
            left = (date.fromisoformat(x["deadline"][:10]) - today).days
            when += (" · closes today" if left <= 0 else
                     f" · {left} day{'' if left == 1 else 's'} left")
            out.append(badge(color, when, "event"))
        else:
            out.append(badge("gray", when, "event"))
    if x.get("published"):
        out.append(badge("gray", f"Published {nice_date(x['published'])}", "campaign"))
    return " ".join(out)


def tender_counts(sugg: list[dict], today: date | None = None) -> str:
    """How many results are in each state, most actionable first."""
    states = [tender_state(x, today) for x in sugg]
    order = ["closing", "open", "deadline passed, no award published", "no award published",
             "awarded", "cancelled"]
    return " ".join(badge(STATES[s][0], f"{states.count(s)} {STATES[s][2].lower()}", STATES[s][1])
                    for s in order if s in states)
