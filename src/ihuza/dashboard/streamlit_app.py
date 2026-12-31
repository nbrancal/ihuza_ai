"""Ihuza AI dashboard.

    streamlit run src/ihuza/dashboard/streamlit_app.py
        (uses the built-in API; or set IHUZA_API_URL=http://127.0.0.1:8000 to call a running
         `uvicorn ihuza.api.main:app`)

Look and feel: .streamlit/config.toml (theme, fonts) and src/ihuza/dashboard/style.css (layout, cards).
Every figure shown comes from the API's /version endpoint (src/artifacts/metadata.json), so the
app, README and reports quote the same numbers.
Suggestions only: a person decides.
Source: Rwanda Public Procurement Authority, Umucyo OCDS open data, CC BY-NC-SA 4.0.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

# make src/ importable when run with `streamlit run` and the package is not installed
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ihuza.dashboard.client import ApiError, IhuzaClient  # noqa: E402
from ihuza.dashboard.labels import (badge, nice_date, tender_badges,  # noqa: E402
                                    tender_counts, tokens)

APP = Path(__file__).resolve().parent
SOURCE = ("Source: Rwanda Public Procurement Authority, Umucyo OCDS open data, "
          "CC BY-NC-SA 4.0.")
UMUCYO = "https://www.umucyo.gov.rw"

st.set_page_config(page_title="Ihuza AI: find buyers for what you sell", page_icon="🤝",
                   layout="wide", initial_sidebar_state="expanded")
st.html(f"<style>{(APP / 'style.css').read_text(encoding='utf-8')}</style>")


@st.cache_resource(show_spinner="Loading the Ihuza model ...")
def get_client() -> IhuzaClient:
    return IhuzaClient()


@st.cache_data(ttl=600, show_spinner=False)
def cached_get(path: str, **params):
    return get_client().get(path, **params)


api = get_client()
ss = st.session_state

PERSIST = ("bhow", "bprod", "bname", "bcat", "bdesc", "bdist", "bcap", "sq", "ssel",
           "tsrc", "tq", "tsel", "ttext", "tbuy", "tmode", "twl", "tk", "rmetric", "rreq",
           "oprod", "ostatus", "ok")
for _k in PERSIST:
    if _k in ss:
        ss[_k] = ss[_k]

PRODUCT_EXAMPLES = {
    ":material/grass: Maize flour & beans": "Maize flour, beans and cooking oil",
    ":material/translate: Kinyarwanda": "Ifu y'ibigori, ibishyimbo n'amavuta yo guteka",
    ":material/computer: Laptops & printers": "Laptops, desktop computers and printers",
    ":material/park: Tree seedlings": "Production of tree seedlings (eucalyptus, grevillea, "
                                      "fruit trees)",
    ":material/medication: Medical supplies": "Medical consumables: gloves, syringes, reagents",
}
NEED_EXAMPLES = {
    ":material/park: Eucalyptus seedlings": "Production of 10,000 seedlings of Eucalyptus "
                                            "maidenii — Nyabihu District",
    ":material/computer: Laptops & printers": "Supply of laptops, desktop computers and printers",
    ":material/grass: Maize flour & beans": "Supply of maize flour, beans and cooking oil for "
                                            "school feeding",
    ":material/local_gas_station: Fuel": "Supply of fuel (diesel and petrol) for vehicles",
    ":material/construction: Building materials": "Supply of cement, iron sheets and "
                                                  "construction materials",
}
DISTRICTS = ["", "Bugesera", "Burera", "Gakenke", "Gasabo", "Gatsibo", "Gicumbi", "Gisagara",
             "Huye", "Kamonyi", "Karongi", "Kayonza", "Kicukiro", "Kirehe", "Muhanga", "Musanze",
             "Ngoma", "Ngororero", "Nyabihu", "Nyagatare", "Nyamagabe", "Nyamasheke", "Nyanza",
             "Nyarugenge", "Nyaruguru", "Rubavu", "Ruhango", "Rulindo", "Rusizi", "Rutsiro",
             "Rwamagana"]
STATUS_LABEL = {"awarded": "awarded", "open": "open (deadline not passed)",
                "cancelled": "cancelled", "deadline passed, no award published":
                "deadline passed, no award published", "no award published": "no award published"}


# ---------------------------------------------------------------- small helpers
def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def pct(x, d: int = 1) -> str:
    """One format for every rate in the app: 0.3348 -> '33.5%'."""
    return "–" if x is None else f"{100 * x:.{d}f}%"


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else ('es' if word.endswith(('ch', 'sh', 's')) else 's')}"


def section(title: str, sub: str = ""):
    st.markdown(f"<div class='hz-section'><h2>{esc(title)}</h2>"
                + (f"<p>{esc(sub)}</p>" if sub else "") + "</div>", unsafe_allow_html=True)


def label(text: str):
    st.markdown(f"<div class='hz-label'>{esc(text)}</div>", unsafe_allow_html=True)


def kpis(items: list[tuple[str, str, str, str]]):
    cells = "".join(f"<div class='hz-kpi {a}'><b>{esc(v)}</b><span>{esc(l)}</span>"
                    + (f"<small>{esc(n)}</small>" if n else "") + "</div>"
                    for v, l, n, a in items)
    st.markdown(f"<div class='hz-kpis'>{cells}</div>", unsafe_allow_html=True)


def empty_state(icon: str, title: str, text: str):
    st.markdown(f"<div class='hz-empty'><div class='big'>{icon}</div><h3>{esc(title)}</h3>"
                f"<div>{esc(text)}</div></div>", unsafe_allow_html=True)


def evidence_list(items: list[dict], with_buyer: bool):
    if not items:
        st.caption("No single past tender is worded closely enough to show here.")
        return
    rows = []
    for e in items:
        extra = []
        if with_buyer and e.get("buyer"):
            extra.append(esc(e["buyer"]))
        if e.get("outcome"):
            extra.append(f"<span class='hz-chip {'good' if e['outcome'] == 'won' else ''}'>"
                         f"{esc(e['outcome'])}</span>")
        rows.append(f"<li><span class='y'>{e['year']}</span><div>{esc(e['title'])}"
                    + (f"<div class='o'>{' · '.join(extra)}</div>" if extra else "")
                    + "</div></li>")
    st.markdown("<ul class='hz-evi'>" + "".join(rows) + "</ul>", unsafe_allow_html=True)


def send_feedback(kind: str, query_id: str, suggested_id: str, rank: int, vote: int):
    comment = ss.get(f"cm_{kind}_{query_id}_{rank}", "")
    try:
        api.post("/feedback", {"kind": kind, "query_id": query_id, "suggested_id": suggested_id,
                               "rank": rank, "vote": vote, "comment": comment or None})
        ss.setdefault("voted", {})[(kind, query_id, rank)] = vote
        st.toast("Thank you, feedback saved." if vote == 1 else "Noted, thank you.",
                 icon=":material/thumb_up:" if vote == 1 else ":material/thumb_down:")
    except ApiError as e:
        st.toast(f"Could not save feedback: {e.detail}", icon=":material/warning:")


def feedback_row(kind: str, query_id: str, suggested_id: str, rank: int):
    voted = ss.get("voted", {}).get((kind, query_id, rank))
    if voted:
        st.caption(":material/thumb_up:" if voted == 1 else ":material/thumb_down:",
                   help="Thanks, your feedback is saved")
        return
    with st.container(horizontal=True, vertical_alignment="center", gap="small",
                      key=f"fb_{kind}_{query_id}_{rank}"):
        st.button("", icon=":material/thumb_up:", type="tertiary", help="Helpful",
                  key=f"up_{kind}_{query_id}_{rank}", on_click=send_feedback,
                  args=(kind, query_id, suggested_id, rank, 1))
        st.button("", icon=":material/thumb_down:", type="tertiary", help="Not helpful",
                  key=f"dn_{kind}_{query_id}_{rank}", on_click=send_feedback,
                  args=(kind, query_id, suggested_id, rank, -1))
        with st.popover("", icon=":material/chat_bubble:", type="tertiary",
                        help="Add a comment"):
            st.text_input("Comment (optional)", max_chars=280,
                          key=f"cm_{kind}_{query_id}_{rank}",
                          placeholder="No names or phone numbers",
                          help="Saved with your Helpful / Not helpful click.")


def short(text: str, n: int = 60) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def export_button(rows: list[dict], filename: str, key: str):
    """Download the shortlist on screen as CSV (opens in Excel / Google Sheets)."""
    if rows:
        st.download_button("Export CSV", pd.DataFrame(rows).to_csv(index=False).encode("utf-8"),
                           filename, "text/csv", icon=":material/download:", key=key,
                           type="tertiary")


GREEN, INK2, GRID = "#0E7C5A", "#3F5852", "#E6ECE7"


def bar_chart(df: pd.DataFrame, cat: str, val: str, *, horizontal: bool, title: str,
              cat_title: str, val_title: str, fmt: str = ",.0f", height: int = 260,
              labels: bool = False, sort=None):
    """One style for every single-series bar chart: one hue, 4px rounded data end,
    recessive grid, hover tooltip. Single series, so no legend."""
    c = alt.X if horizontal else alt.Y
    k = alt.Y if horizontal else alt.X
    base = alt.Chart(df).encode(
        k(f"{cat}:N", title=None, sort=sort if sort is not None else "-x" if horizontal else None,
          axis=alt.Axis(labelLimit=230, labelFontSize=12, labelAngle=0, ticks=False,
                        labelPadding=6)),
        c(f"{val}:Q", title=None,
          axis=alt.Axis(format=fmt, tickCount=4, grid=True, labelFontSize=11, domain=False,
                        ticks=False)))
    bars = base.mark_bar(color=GREEN, cornerRadiusEnd=4,
                         **({"height": {"band": 0.72}} if horizontal else
                            {"width": {"band": 0.72}})).encode(
        tooltip=[alt.Tooltip(f"{cat}:N", title=cat_title),
                 alt.Tooltip(f"{val}:Q", title=val_title, format=fmt)])
    chart = bars
    if labels:
        chart = bars + base.mark_text(align="left", dx=5, fontSize=12, fontWeight=600,
                                      color="#102A26").encode(
            text=alt.Text(f"{val}:Q", format=fmt))
    st.markdown(f"<div class='hz-chart-t'>{esc(title)}</div>", unsafe_allow_html=True)
    st.altair_chart(
        # fixed padding: the chart is sized to its card before the web font loads, so give
        # axis and value labels room instead of letting them clip at the card edge
        chart.properties(height=height, padding={"left": 16, "right": 28, "top": 4, "bottom": 4})
        .configure_view(strokeWidth=0)
        .configure_axis(gridColor=GRID, labelColor=INK2)
        .configure(background="transparent"),
        width="stretch")


def show_error(e: ApiError):
    if e.status == 422 and isinstance(e.detail, list):
        st.warning("Please check the input: " + "; ".join(d.get("msg", "") for d in e.detail),
                   icon=":material/edit:")
    else:
        st.warning(str(e.detail), icon=":material/lightbulb:")


def fresh(key: str, sig: tuple):
    """Results are shown only for the inputs they were computed from. Any change to the
    inputs hides them until the user searches again (no stale results)."""
    saved = ss.get(key)
    if saved and saved["sig"] == sig:
        return saved["data"]
    if saved:
        st.info("The inputs changed since the last search. Press the button again to update "
                "the results.", icon=":material/refresh:")
    return None


def run(key: str, sig: tuple, path: str, body: dict, spinner: str):
    with st.spinner(spinner):
        try:
            ss[key] = {"sig": sig, "data": api.post(path, body), "serial": time.time()}
        except ApiError as e:
            ss.pop(key, None)
            show_error(e)


def fill(target: str, pick_key: str, examples: dict):
    pick = ss.get(pick_key)
    if pick:
        ss[target] = [examples[pick]]
        ss[pick_key] = None


# ---------------------------------------------------------------- type-ahead products
def product_file() -> Path:
    """products.json of the version in use (a data update or the committed one)."""
    committed = APP.parents[1] / "artifacts" / "products.json"
    if api.base_url:
        return committed
    from ihuza.api.main import state
    path = state.get("folder", committed.parent) / "products.json"
    return path if path.exists() else committed


@st.cache_data(ttl=3600, show_spinner=False)
def product_names() -> list[str]:
    """Product names bought in past goods tenders (src/artifacts/products.json, built by
    ihuza.pipeline.make_products), most common first."""
    path = product_file()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def with_variants(picks: list[str]) -> str:
    """Request text for the picks. A one-word pick also gets its singular or plural
    ("Bananas" -> "Bananas, banana"): tenders use either form, and word matching treats
    them as different words."""
    out = list(picks)
    for p in picks:
        w = p.strip().lower()
        if re.fullmatch(r"[a-z]{4,}", w):
            alt = w[:-1] if w.endswith("s") and not w.endswith("ss") else w + "s"
            out.append(alt)
    return ", ".join(dict.fromkeys(out))


def product_picker(key: str, label_text: str, placeholder: str, examples: dict) -> str:
    """Type part of a word ("elect") and pick matching products, or press Enter to keep
    your own words. Returns the picks joined into one request text; ss[key + '_shown']
    keeps the picks as the user sees them (for the chat question)."""
    if isinstance(ss.get(key), str):          # value saved by an older version of the page
        ss[key] = [ss[key]] if ss[key].strip() else []
    extra = [v for v in ss.get(key) or [] if v]
    options = list(dict.fromkeys(extra + list(examples.values()) + product_names()))
    picked = st.multiselect(
        label_text, options, key=key, accept_new_options=True, placeholder=placeholder,
        filter_mode="contains", select_all=False,
        help="Start typing, for example “elect”, and choose from products bought in past "
             "public tenders. Pick several, or press Enter to use your own words.")
    picks = [p.strip() for p in picked if p and p.strip()]
    ss[key + "_shown"] = ", ".join(picks)
    return with_variants(picks)


# ---------------------------------------------------------------- chat-style answers
def md(text) -> str:
    """Escape text for markdown so names and titles show as written."""
    return re.sub(r"([\\`*_\[\]<>#|~])", r"\\\1", str(text if text is not None else ""))


def _typed(text: str):
    for tok in tokens(text):
        yield tok
        if tok.strip():
            time.sleep(0.018)


def chat_results(question: str, intro: str, items: list[dict], outro: str, result_key: str,
                 export: tuple | None = None):
    """The request as the user's message, then the answer typed out like a chat reply: an
    opening line, one paragraph per result with its evidence folded underneath and icon-only
    feedback buttons, and a closing line. Typed once per search; reruns show it at once.

    items: {"rank", "text", "fold": label, "evidence": callable, "fb": feedback_row args}."""
    with st.chat_message("user", avatar=":material/person:"):
        st.markdown(question)
    with st.chat_message("assistant", avatar=":material/handshake:"):
        tag = f"{result_key}:{(ss.get(result_key) or {}).get('serial')}"
        typed = ss.setdefault("typed", set())
        typing = tag not in typed

        def say(text: str):
            if typing:
                st.write_stream(_typed(text))
            else:
                st.markdown(text)

        say(intro)
        for it in items:
            with st.container(key=f"chat_{result_key}_{it['rank']}"):
                say(it["text"])
                if it.get("evidence"):
                    with st.expander(it.get("fold", "Evidence and next step"),
                                     icon=":material/fact_check:"):
                        it["evidence"]()
                if it.get("fb"):
                    feedback_row(*it["fb"])
        if outro:
            say(outro)
        if export:
            export_button(*export)
        typed.add(tag)


def understood(res: dict) -> str:
    words = (res.get("translated_words") or [])[:3]
    return f" (I read your words as: {md(', '.join(words))})" if words else ""


def buyer_evidence(b: dict):
    if b.get("products"):
        st.markdown("**Matching product words:** " + ", ".join(md(p) for p in b["products"]))
    if b.get("last_related"):
        lr = b["last_related"]
        st.markdown(f"**Most recent related procurement:** {md(lr['title'])} "
                    f"({lr.get('date') or lr['year']})")
    label("Past tenders by this buyer with close wording")
    evidence_list(b.get("evidence") or [], with_buyer=False)
    st.markdown(f"<div class='hz-next'><b>Suggested next step.</b> {esc(b['next_step'])} "
                f"<a href='{UMUCYO}' target='_blank'>Open Umucyo</a></div>",
                unsafe_allow_html=True)


def buyers_chat(res: dict, what: str, kind: str, query_id: str, registered: bool) -> tuple:
    sugg = res["suggestions"]
    if not sugg:
        return (f"I could not find a public buyer with clear evidence for *{md(what)}*. Try "
                "other words, or pick a product from the list.", [], "")
    intro = (f"I found **{plural(len(sugg), 'public buyer')}** for *{md(what)}*{understood(res)}. "
             "Here they are, strongest evidence first:")
    if registered and res.get("description"):
        intro = f"From the records: {md(res['description'])}\n\n" + intro
    items = []
    for b in sugg:
        n = b.get("related_tenders") or 0
        bits = []
        if registered:
            pw, pb = b.get("past_wins") or 0, b.get("past_bids") or 0
            bits.append(badge("green", f"you won {plural(pw, 'tender')} here", "emoji_events") if pw else
                        badge("orange", f"you bid {plural(pb, 'time')}, no win yet") if pb else
                        badge("violet", "new buyer for you"))
        if n:
            last = (b.get("last_related") or {}).get("year")
            bits.append("ran " + badge("green", plural(n, "related tender")) + " since 2018"
                        + (", most recently in " + badge("blue", last) if last else ""))
        ev = (b.get("evidence") or [None])[0]
        if ev:
            bits.append(f"for example “{md(short(ev['title'], 70))}” ({ev['year']})")
        items.append({"rank": b["rank"],
                      "text": f"**{b['rank']}. {md(b['name'])}**: " + "; ".join(bits) + ".",
                      "evidence": lambda b=b: buyer_evidence(b),
                      "fb": (kind, query_id, b["buyer_id"], b["rank"])})
    outro = ("These are suggestions from public records; check Umucyo before you bid. "
             "A person decides.")
    return intro, items, outro


def tender_evidence(x: dict):
    if x.get("shared_words"):
        st.markdown("**Shared words:** " + ", ".join(md(w) for w in x["shared_words"]))
    st.markdown(f"**Buyer:** {md(x['buyer_name'])}  \n**Status:** "
                f"{STATUS_LABEL.get(x['status'], x['status'])}")
    st.caption(f"Tender reference: {x['ocid']}")
    st.markdown(f"<div class='hz-next'><b>Next step.</b> Search the tender title on "
                f"<a href='{UMUCYO}' target='_blank'>Umucyo</a> for the documents, the "
                f"current status and the deadline.</div>", unsafe_allow_html=True)


def tenders_chat(res: dict, what: str, only_open: bool = False) -> tuple:
    sugg = res["suggestions"]
    if not sugg and only_open:
        n = res.get("n_related", 0)
        return (f"I found **no open tender** for *{md(what)}*{understood(res)} in the data I "
                f"have. {plural(n, 'earlier tender')} {'is' if n == 1 else 'are'} close to it "
                "and can show you who buys these products.", [], "")
    if not sugg:
        return (f"I found no recent tender worded like *{md(what)}*. Try a broader word, or "
                "another product from the list.", [], "")
    kind = "open tender" if only_open else "recent tender"
    intro = (f"I found **{plural(len(sugg), kind)}** for *{md(what)}*"
             f"{understood(res)}{', closest deadline first' if only_open else ''}: "
             f"{tender_counts(sugg)}")
    items = []
    for x in sugg:
        items.append({"rank": x["rank"],
                      "text": f"**{x['rank']}. {md(short(x['title'], 90))}**, by "
                              f"{md(x['buyer_name'])}  \n{tender_badges(x)}",
                      "evidence": lambda x=x: tender_evidence(x),
                      "fb": ("opportunity", res["query_id"], x["ocid"], x["rank"])})
    outro = ("Search a title on Umucyo for the documents and the latest status. "
             + ("Check the exact closing hour there too." if only_open else
                "Awarded tenders still show who buys your products."))
    return intro, items, outro


def supplier_evidence(x: dict):
    if x.get("description"):
        st.markdown(f"**From the records:** {md(x['description'])}")
    label("Related past tenders it took part in")
    evidence_list(x.get("evidence") or [], with_buyer=True)
    st.caption(f"All tenders: {x['past_wins']} won of {x['past_bids']} taken part in. "
               "Eligibility, prices and capacity are not checked.")
    st.markdown("<div class='hz-next'><b>Suggested next step.</b> Check the firm's "
                f"registration and past contracts on <a href='{UMUCYO}' target='_blank'>"
                "Umucyo</a> before inviting it.</div>", unsafe_allow_html=True)


def suppliers_chat(res: dict, what: str) -> tuple:
    sugg = res["suggestions"]
    if not sugg:
        return (f"I could not find suppliers with a clear record for *{md(what)}*. Try other "
                "words, or switch off a filter.", [], "")
    who = "emerging suppliers" if res["mode"] != "standard" else "suppliers"
    intro = (f"Here {'is' if len(sugg) == 1 else 'are'} the **{len(sugg)} {who}** with the "
             f"strongest record for *{md(what)}*"
             + (f" (buyer: {md(res['buyer_name'])})" if res.get("buyer_name") else "")
             + f"{understood(res)}:")
    winners = set(res.get("actual_winners") or [])
    items = []
    for x in sugg:
        n, w = x.get("related_tenders") or 0, x.get("related_wins") or 0
        bits = [f"took part in {plural(n, 'similar tender')} and "
                + badge("green" if w else "gray", f"won {w}", "emoji_events") if n else
                "no closely related past tender, but it works in this product area"]
        if x.get("last_active"):
            bits.append("last active " + badge("blue", x["last_active"]))
        tags = (" " + badge("violet", "woman-led") if x.get("woman_led") else "") + \
               (" " + badge("orange", "the real winner", "trophy") if x["name"] in winners else "")
        items.append({"rank": x["rank"],
                      "text": f"**{x['rank']}. {md(x['name'])}**{tags}: " + "; ".join(bits) + ".",
                      "evidence": lambda x=x: supplier_evidence(x),
                      "fb": ("tender", res["query_id"], x["supplier_id"], x["rank"])})
    outro = ""
    if winners:
        hit = [x for x in sugg if x["name"] in winners]
        outro = (f"This tender was awarded to {md(', '.join(sorted(winners)))}; "
                 + (f"I ranked it **#{hit[0]['rank']}**. " if hit else
                    f"it is not in this top {len(sugg)}. ")
                 + ("The model learns from new awards as they are published, so this may be one it has "
                    "already learned from. " if V.get("trained_through") else ""))
    outro += "Prices, eligibility and capacity are not checked; a person decides."
    return intro, items, outro


# ---------------------------------------------------------------- service status
try:
    HEALTH, V = api.get("/health"), cached_get("/version")
except Exception as e:  # noqa: BLE001
    st.error(f"The Ihuza service is not reachable: {e}")
    st.stop()
DATA = V["data"]
T25, T25S = V["test_2025"], V.get("test_2025_short") or {}
APPV = V.get("app_view_2025") or {}
S2B = V.get("supplier_to_buyer_2025") or {}
B2B = V.get("business_to_buyer_2025") or {}
YEARS = DATA["years"].replace("-", "–")

# ---------------------------------------------------------------- sidebar
LOGO = ("<svg width='34' height='34' viewBox='0 0 38 38' aria-hidden='true'>"
        "<rect width='38' height='38' rx='11' fill='#F5C04A'/>"
        "<circle cx='12' cy='19' r='5' fill='#0F2B26'/><circle cx='26' cy='19' r='5' "
        "fill='none' stroke='#0F2B26' stroke-width='3'/>"
        "<path d='M16 19h6' stroke='#0F2B26' stroke-width='3' stroke-linecap='round'/></svg>")
OK = HEALTH["status"] == "ok"
LAT = V.get("latency") or {}

PAGES = {"overview": ":material/dashboard: Overview",
         "buyers": ":material/storefront: Find buyers",
         "opportunities": ":material/campaign: Recent tenders",
         "suppliers": ":material/groups: Find suppliers",
         "model": ":material/insights: Model & method",
         "feedback": ":material/forum: Feedback"}

with st.sidebar:
    st.markdown(f"<div class='hz-brand'>{LOGO}<div><b>Ihuza<span> AI</span></b>"
                "<small>Procurement matching</small></div></div>",
                unsafe_allow_html=True)
    st.markdown("<div class='hz-nav-h'>Menu</div>", unsafe_allow_html=True)
    PAGE = st.radio("Menu", list(PAGES), format_func=PAGES.get, key="page",
                    label_visibility="collapsed")
    if V.get("data_through"):
        st.caption(f"Data updated to {nice_date(V['data_through'])}")

# ---------------------------------------------------------------- header (overview only)
if PAGE == "overview":
    st.markdown(
    f"""<div class='hz-top'>
  <div class='hz-top-main'>
    <span class='eyebrow'>Public procurement intelligence · Rwanda</span>
    <h1>Find buyers for <em>what you sell</em></h1>
    <p class='lead'>Match Rwandan suppliers with the public institutions that buy their
    products, and buyers with suppliers that have a track record. Every match shows the
    public records behind it.</p>
  </div>
  <div class='hz-stats'>
    <div class='hz-stat'><b>{DATA['n_tenders']:,}</b><span>past goods tenders</span></div>
    <div class='hz-stat'><b>{DATA['n_buyers']:,}</b><span>public buyers</span></div>
    <div class='hz-stat'><b>{DATA['n_suppliers']:,}</b><span>suppliers</span></div>
    <div class='hz-stat'><b>{esc(DATA['years'])}</b><span>years covered</span></div>
  </div>
</div>""", unsafe_allow_html=True)



# ---------------------------------------------------------------- tab 0: overview
if PAGE == "overview":
    section("Market overview",
            "Rwanda's public goods procurement at a glance, from the open Umucyo records.")
    try:
        OV = cached_get("/stats/overview")
    except ApiError as e:
        OV = None
        show_error(e)
    if OV:
        sup, t26 = OV["suppliers"], OV["tenders_2026"]
        awarded = next((x["n"] for x in t26["by_status"] if x["status"] == "awarded"), 0)
        kpis([(f"{t26['total']:,}", "Recent goods tenders tracked",
               f"{pct(awarded / t26['total'], 0) if t26['total'] else '–'} already awarded", ""),
              (f"{sup['active_recent']:,}", f"Suppliers active since {sup['recent_from']}",
               f"of {sup['total']:,} in the records", "lake"),
              (f"{sup['emerging_active']:,}", "Emerging suppliers",
               "active recently, 0–3 past wins", "sun"),
              (pct(sup["woman_led"] / sup["total"], 0) if sup["total"] else "–",
               "Woman-led suppliers", f"{sup['woman_led']:,} firms tagged in the records",
               "clay")])

        c1, c2 = st.columns(2, gap="large")
        with c1, st.container(key="chart_years"):
            yrs = pd.DataFrame(OV["tenders_per_year"])
            if len(yrs):
                yrs["year"] = yrs["year"].astype(str)
                bar_chart(yrs, "year", "n", horizontal=False, cat_title="Year",
                          val_title="Goods tenders", title=f"Goods tenders per year, {YEARS}")
                st.caption("The records the model learned from.")
        with c2, st.container(key="chart_months"):
            mon = pd.DataFrame(t26["by_month"])
            if len(mon):
                mon["label"] = pd.to_datetime(mon["month"]).dt.strftime("%b %y")
                bar_chart(mon, "label", "n", horizontal=False, cat_title="Month",
                          val_title="Tenders published", sort=list(mon["label"]),
                          title="Recent goods tenders by month published")
                st.caption(f"{pd.to_datetime(mon['month'].iloc[-1]):%B %Y} may be incomplete "
                           "in the data release.")

        c3, c4 = st.columns(2, gap="large")
        with c3, st.container(key="chart_buyers"):
            tb = pd.DataFrame(OV["top_buyers"])
            tb["buyer"] = tb["name"].map(lambda x: short(x, 42))
            bar_chart(tb, "buyer", "n_tenders", horizontal=True, labels=True, height=330,
                      cat_title="Buyer", val_title=f"Goods tenders {YEARS}",
                      title=f"Most active public buyers, {YEARS}")
            st.caption("Goods tenders run by each institution.")
        with c4, st.container(key="chart_status"):
            stt = pd.DataFrame(t26["by_status"])
            stt["label"] = stt["status"].map(lambda x: STATUS_LABEL.get(x, x).capitalize())
            bar_chart(stt, "label", "n", horizontal=True, labels=True, height=330,
                      cat_title="Status", val_title="Recent tenders",
                      title="Status of recent goods tenders")
            st.caption("As published in the data release; check Umucyo for the latest.")

        with st.expander("Table view", icon=":material/table:"):
            t1, t2 = st.columns(2)
            t1.dataframe(pd.DataFrame(OV["top_buyers"]).rename(
                columns={"name": "Buyer", "n_tenders": f"Goods tenders {YEARS}"}),
                hide_index=True, width="stretch")
            t2.dataframe(pd.DataFrame(t26["top_buyers"]).rename(
                columns={"name": "Buyer", "n": "Recent tenders"}),
                hide_index=True, width="stretch")

        st.markdown("<div class='hz-entries'>"
                    "<div class='hz-entry'>"
                    "<b>Supplier looking for buyers?</b><span>Open <i>Find buyers</i> to see who "
                    "bought products like yours, and <i>Recent tenders</i> to see who is buying "
                    "them now.</span></div>"
                    "<div class='hz-entry'><b>Buyer looking for suppliers?</b><span>Open "
                    "<i>Find suppliers</i>: describe a need, or explore recent tenders.</span>"
                    "</div></div>", unsafe_allow_html=True)

# ---------------------------------------------------------------- tab 1: find buyers
if PAGE == "buyers":
    section("Who will buy my products?",
            "See which public institutions have bought products like yours, with the records "
            "behind each suggestion. No past bids or wins needed.")
    left, right = st.columns([5, 7], gap="large")
    with left, st.container(key="panel_supplier"):
        how = st.segmented_control(
            "How", ["describe", "registered"], default="describe", key="bhow",
            format_func={"describe": ":material/edit: Describe products",
                         "registered": ":material/badge: Registered firm"}.get,
            label_visibility="collapsed", width="stretch") or "describe"
        if how == "describe":
            label("Try an example")
            st.pills("Examples", list(PRODUCT_EXAMPLES), key="bex_pick",
                     on_change=fill, args=("bprod", "bex_pick", PRODUCT_EXAMPLES),
                     label_visibility="collapsed")
            prod = product_picker("bprod", "What products do you supply?",
                                  "Start typing a product, e.g. elect, milk, charcoal ...",
                                  PRODUCT_EXAMPLES)
            with st.expander("More details (optional)", icon=":material/tune:"):
                bcat = st.text_input("Product category", key="bcat", max_chars=200,
                                     placeholder="e.g. food, ICT equipment, seedlings")
                bdesc = st.text_area("Short description", key="bdesc", height=68,
                                     max_chars=4000,
                                     placeholder="What you make or trade, and for whom")
                bname = st.text_input("Business name", key="bname", max_chars=200)
                c3, c4 = st.columns(2)
                bdist = c3.selectbox("District", DISTRICTS, key="bdist",
                                     format_func=lambda d: d or "Not given")
                bcap = c4.text_input("Capacity", key="bcap", max_chars=200,
                                     placeholder="e.g. 5 tonnes a month")
                st.markdown("<div class='hz-note'>Business name, district and capacity are "
                            "not used for ranking: the records hold no reliable buyer "
                            "locations or contract sizes.</div>", unsafe_allow_html=True)
            sig = ("biz", prod.strip(), bname.strip(), bcat.strip(), bdesc.strip(), bdist,
                   bcap.strip())
            if st.button("Find buyers", type="primary", icon=":material/auto_awesome:",
                         disabled=len(prod.strip()) < 3, key="bgo", width="stretch"):
                body = {"products": prod.strip(), "k": 5}
                body |= {k: v for k, v in (("business_name", bname.strip()),
                                           ("category", bcat.strip()),
                                           ("description", bdesc.strip()),
                                           ("district", bdist), ("capacity", bcap.strip())) if v}
                run("biz_res", sig, "/match/business", body,
                    f"Comparing with {DATA['n_buyers']} public buyers ...")
        else:
            q = st.text_input("Search your business by name", key="sq", icon=":material/search:",
                              placeholder="Type part of a registered company name")
            rows = cached_get("/suppliers", q=q, limit=50)
            sid = None
            if not rows:
                st.info("No registered company matches that name. Try “Describe my business”.",
                        icon=":material/search_off:")
            else:
                labels = {r["supplier_id"]: f"{r['display_name']} — {r['n_wins']} wins from "
                                            f"{r['n_bids']} tenders" for r in rows}
                sid = st.selectbox("Business", list(labels), format_func=labels.get, key="ssel")
            sig = ("reg", sid)
            if st.button("Find buyers", type="primary", icon=":material/auto_awesome:",
                         disabled=sid is None, key="sgo", width="stretch"):
                run("sup_res", sig, "/match/supplier", {"supplier_id": sid, "k": 5},
                    f"Comparing with {DATA['n_buyers']} public buyers ...")

    with right:
        if how == "describe":
            res = fresh("biz_res", sig)
            if res:
                what = short(ss.get("bprod_shown", prod), 80)
                chat_results(f"Who will buy *{md(short(ss.get('bprod_shown', prod), 120))}*?",
                             *buyers_chat(res, what, "business", res["query_id"], False),
                             "biz_res",
                             ([{"rank": b["rank"], "buyer": b["name"],
                                "related_tenders": b.get("related_tenders"),
                                "latest_related": (b.get("last_related") or {}).get("year"),
                                "reason": b["reason"], "next_step": b.get("next_step")}
                               for b in res["suggestions"]], "ihuza_buyers.csv", "exp_biz"))
            elif "biz_res" not in ss:
                empty_state("🏛️", "Ask: who will buy my products?",
                            "Start typing a product, pick it from the list, then press "
                            "Find buyers. The answer appears here.")
        else:
            res = fresh("sup_res", sig)
            if res:
                chat_results(f"Which public buyers suit *{md(res['name'])}*?",
                             *buyers_chat(res, res["name"], "supplier", res["supplier_id"], True),
                             "sup_res",
                             ([{"rank": b["rank"], "buyer": b["name"],
                                "past_wins_with_buyer": b.get("past_wins"),
                                "past_bids_with_buyer": b.get("past_bids"),
                                "related_tenders": b.get("related_tenders"),
                                "reason": b["reason"], "next_step": b.get("next_step")}
                               for b in res["suggestions"]], "ihuza_buyers.csv", "exp_sup"))
            elif "sup_res" not in ss:
                empty_state("🏛️", "Buyers for your firm will appear here",
                            "Search your registered business, pick it, and press Find buyers.")

# ---------------------------------------------------------------- recent tenders for a business
OPP_STATUS = {"open": "Open now", "not_awarded": "Not awarded", "any": "All recent"}


def show_all_tenders():
    ss["ostatus"], ss["opp_again"] = "any", True



if PAGE == "opportunities":
    section("Recent tenders for your products",
            "Goods tenders of the last months whose wording is closest to what you supply. "
            "See who is buying now, and check each tender on Umucyo before bidding.")
    st.info((f"**Tenders up to {nice_date(V['data_through'])}.** " if V.get("data_through") else "")
            + "Umucyo's open data comes out some days after its website. For newer tenders, "
            f"check [Umucyo]({UMUCYO}).", icon=":material/schedule:")
    left, right = st.columns([5, 7], gap="large")
    with left, st.container(key="panel_opp"):
        label("Try an example")
        st.pills("Examples", list(PRODUCT_EXAMPLES), key="oex_pick",
                 on_change=fill, args=("oprod", "oex_pick", PRODUCT_EXAMPLES),
                 label_visibility="collapsed")
        oprod = product_picker("oprod", "What products do you supply?",
                               "Start typing a product, e.g. banana, fuel ...", PRODUCT_EXAMPLES)
        ostatus = st.segmented_control("Show", list(OPP_STATUS), default="open", key="ostatus",
                                       format_func=OPP_STATUS.get, width="stretch",
                                       help="Open now: the deadline has not passed, closest "
                                            "deadline first. Not awarded: also those past "
                                            "their deadline with no award published. All "
                                            "recent: awarded ones too, to see who buys your "
                                            "products.") or "open"
        ok_ = st.select_slider("Results", [5, 10, 25], value=10, key="ok")
        osig = ("opp", oprod.strip(), ostatus, ok_)
        if st.button("Find tenders", type="primary", icon=":material/auto_awesome:",
                     disabled=len(oprod.strip()) < 3, key="ogo", width="stretch") \
                or ss.pop("opp_again", False):
            run("opp_res", osig, "/match/opportunities",
                {"products": oprod.strip(), "status": ostatus, "k": ok_},
                "Comparing with recent tenders ...")

    with right:
        res = fresh("opp_res", osig)
        if res:
            what = short(ss.get("oprod_shown", oprod), 80)
            chat_results(f"Who is buying *{md(short(ss.get('oprod_shown', oprod), 120))}* now?",
                         *tenders_chat(res, what, ostatus == "open"), "opp_res",
                         ([{"rank": x["rank"], "title": x["title"], "buyer": x["buyer_name"],
                            "published": x["published"], "deadline": x["deadline"],
                            "status": x["status"], "shared_words": ", ".join(x["shared_words"]),
                            "ocid": x["ocid"]} for x in res["suggestions"]],
                          "ihuza_recent_tenders.csv", "exp_opp") if res["suggestions"] else None)
            if not res["suggestions"]:
                st.button("Show earlier tenders", icon=":material/history:", key="oall",
                          on_click=show_all_tenders)
        elif "opp_res" not in ss:
            empty_state("📣", "Recent tenders for your products will appear here",
                        "Name the products you supply, then press Find tenders.")

# ---------------------------------------------------------------- tab 2: find suppliers
if PAGE == "suppliers":
    section("Find suppliers for a need",
            "Describe what is needed, or explore recent tenders, and see suppliers with a track "
            "record in similar tenders.")
    body: dict = {}
    tender_title = ""
    left, right = st.columns([5, 7], gap="large")
    with left, st.container(key="panel_tender"):
        src = st.segmented_control(
            "Start from", ["describe", "tender"], default="describe", key="tsrc",
            format_func={"describe": ":material/edit: Describe the need",
                         "tender": ":material/description: Recent tenders"}.get,
            label_visibility="collapsed", width="stretch") or "describe"
        if src == "tender":
            q = st.text_input("Search recent tenders", key="tq", icon=":material/search:",
                              placeholder="Product or buyer: fuel, maize, computers ...")
            rows = cached_get("/tenders/recent", q=q, limit=50)
            if not rows:
                st.info("No recent tender matches that search.", icon=":material/search_off:")
            else:
                labels = {r["ocid"]: f"[{STATUS_LABEL.get(r.get('status'), 'status unknown')}] "
                                     f"{r['title'][:90]} — {r['buyer_name'][:45]}" for r in rows}
                ocid = st.selectbox("Tender", list(labels), format_func=labels.get, key="tsel",
                                    help="Recent goods tenders. Status as published in the "
                                         "open-data release; check Umucyo for the current status. For "
                                         "awarded tenders the real winner is shown after "
                                         "matching, so you can check Ihuza.")
                body = {"ocid": ocid}
                tender_title = next((r["title"] for r in rows if r["ocid"] == ocid), "")
        else:
            label("Try an example")
            st.pills("Examples", list(NEED_EXAMPLES), key="tex_pick",
                     on_change=fill, args=("ttext", "tex_pick", NEED_EXAMPLES),
                     label_visibility="collapsed")
            text = product_picker("ttext", "What is needed?",
                                  "Start typing a product, e.g. CCTV, cement ...", NEED_EXAMPLES)
            buyers = cached_get("/buyers", limit=300)
            bmap = {"": "Any buyer"} | {b["buyer_id"]: b["buyer_name"] for b in buyers}
            bid = st.selectbox("Buyer (optional)", list(bmap), format_func=bmap.get, key="tbuy",
                               help="With a buyer, firms that already bid for it get a small "
                                    "boost.")
            if text.strip():
                body = {"text": text.strip()} | ({"buyer_id": bid} if bid else {})
        mode = st.segmented_control(
            "Who to suggest", ["standard", "new_suppliers"], default="standard", key="tmode",
            format_func={"standard": "All suppliers",
                         "new_suppliers": "Emerging (0–3 wins)"}.get, width="stretch",
            help="'Emerging' looks only at recently active firms with 0–3 past wins and ranks "
                 "them on relevance: a way to widen the field.") or "standard"
        c2, c3 = st.columns([1, 1], vertical_alignment="bottom")
        wl = c2.toggle("Woman-led only", key="twl", help="Firms tagged woman-led in the records.")
        k = c3.select_slider("Results", [3, 5, 10], value=5, key="tk")
        sig = ("t", tuple(sorted(body.items())), mode, wl, k)
        if st.button("Find suppliers", type="primary", icon=":material/auto_awesome:",
                     disabled=not body, key="tgo", width="stretch"):
            run("tender_res", sig, "/match/tender",
                body | {"mode": mode, "woman_led_only": wl, "k": k},
                f"Comparing with {DATA['n_suppliers']:,} suppliers ...")

    with right:
        res = fresh("tender_res", sig)
        if not res:
            if "tender_res" not in ss:
                empty_state("🔎", "Ask: who can supply this?",
                            "Start typing what is needed, pick it from the list, then press "
                            "Find suppliers. The answer appears here.")
        else:
            sugg = res["suggestions"]
            what = short(tender_title if body.get("ocid") else
                         ss.get("ttext_shown") or body.get("text", ""), 80)
            chat_results(f"Who can supply *{md(what)}*?", *suppliers_chat(res, what),
                         "tender_res",
                         ([{"rank": x["rank"], "supplier": x["name"],
                            "woman_led": bool(x.get("woman_led")),
                            "related_tenders": x.get("related_tenders"),
                            "related_wins": x.get("related_wins"),
                            "past_wins": x.get("past_wins"), "past_bids": x.get("past_bids"),
                            "last_active": x.get("last_active"), "reason": x["reason"]}
                           for x in sugg], "ihuza_suppliers.csv", "exp_tender"))

# ---------------------------------------------------------------- tab 3: how it works
NAMES = {"Popularity (most past wins)": "Most popular firms",
         "Incumbent (past wins with this buyer, then popularity)": "Buyer's usual winners",
         "Ihuza without history (text + categories only)": "Ihuza, matching only",
         "Previous model v1 (no categories)": "Ihuza v1",
         "Ihuza v2 (text + categories + history)": "Ihuza v2",
         "Ihuza v3 (0.3 x logistic regression + 0.7 x v2)": "Ihuza v3 (v2 + learned)"}
LIVE = V.get("deployed_row") or "Ihuza v2 (text + categories + history)"
V3_LIVE = LIVE.startswith("Ihuza v3")

if PAGE == "model":
    status = [f"<span class='hz-dot {'' if OK else 'warn'}'></span>"
              f"{'Service operational' if OK else 'Service ' + esc(HEALTH['status'])}",
              f"Model {esc(V['model_version'])}", f"Updated {esc(V['built'])}",
              f"Trained on {esc(V['trained_on'])}", esc(api.mode)]
    if LAT.get("median_ms"):
        status.insert(3, f"{LAT['median_ms']:.0f} ms median response")
    st.markdown("<div class='hz-status'>" + "".join(f"<span>{x}</span>" for x in status)
                + "</div>", unsafe_allow_html=True)
    section("How the model works", "Every step uses public records and can be checked.")
    steps = [("Learn from records", f"Rwanda's public procurement records (Umucyo, "
              f"{DATA['years']}, goods): who bought what, who bid, who won."),
             ("Build profiles", "Each tender becomes a word profile (description, plan line, "
              "lots, items) plus its standard product categories (UNSPSC)."),
             ("Rank", "Suppliers: word and category match with the tenders they bid on and "
              "won, plus small bonuses for experience and recent activity"
              + ("; a learned model (logistic regression, trained on past winners) adjusts the "
                 "order" if V3_LIVE else "") + ". Buyers: match with what they bought before."),
             ("Check relevance", "A supplier is shown only if its past tenders share the "
              "request's words and product categories."),
             ("Show the evidence", "Each suggestion lists the real past tenders behind it. "
              "Nothing is invented; scores are never shown as chances of winning."),
             ("Listen", "Users mark suggestions helpful or not; this guides the next version.")]
    st.markdown("<div class='hz-steps'>" + "".join(
        f"<div class='hz-step'><span class='n'>{i}</span><h4>{esc(t)}</h4><p>{esc(d)}</p></div>"
        for i, (t, d) in enumerate(steps, 1)) + "</div>", unsafe_allow_html=True)

    section("Does it work?",
            "Built on 2018–2024, then tested once on 2025 goods tenders it had never seen.")
    full = APPV.get("full") or {}
    kpis([(pct(T25["Hit@5"]), "Real winner in the top 5",
           f"2025 test, {T25.get('n_tenders', 0):,} tenders"
           + (", as ranked in the app" if V3_LIVE else ", all candidates"), ""),
          (pct(full.get("Hit@5")), "Same, as filtered in the app",
           "only relevant suppliers shown", "lake"),
          (pct(full.get("off_category@5")), "Suggestions from the wrong trade",
           "app view, lower is better", "clay"),
          (pct(S2B.get("Hit@5")), "Firms with a real 2025 buyer in their top 5",
           f"{S2B.get('n_suppliers', 0):,} registered suppliers", "sun")])
    if B2B:
        st.caption(f"Describe-my-business (no history used): the buyer of a 2025 tender was in "
                   f"the top 5 for {pct(B2B.get('Hit@5'))} of {B2B.get('n', 0):,} short "
                   f"descriptions (buyer-popularity baseline {pct(B2B.get('baseline_Hit@5'))}).")

    wk = V.get("weekly_check")
    if wk:
        n5 = {k: wk[k]["new"]["Hit@5"] for k in ("full", "short")}
        c5 = {k: wk[k]["current"]["Hit@5"] for k in ("full", "short")}
        st.info(f"**Latest model check** (data to {nice_date(V['data_through'])}). On "
                f"{wk['n_tenders']:,} tenders awarded since {nice_date(wk['cut'])}, unseen by "
                f"both, the retrained model put the real winner in the top 5 for "
                f"**{pct(n5['full'])}** (original model {pct(c5['full'])}); for one-line "
                f"requests {pct(n5['short'])} (original {pct(c5['short'])}). "
                + ("The retrained model is in use." if V.get("model_updated") else
                   "It did not pass, so the earlier model stays in use.")
                + " The figures above are the original 2025 test and do not change.",
                icon=":material/update:")

    res_all, res_short = V.get("test_results") or {}, V.get("test_results_short") or {}
    if res_all:
        c1, c2 = st.columns([1.3, 1])
        metric = c1.segmented_control(
            "Measure", ["Hit@5", "off_category@5"], default="Hit@5", key="rmetric",
            format_func={"Hit@5": "Finds the real winner",
                         "off_category@5": "Wrong-trade suggestions"}.get) or "Hit@5"
        request = c2.segmented_control(
            "Request", ["full", "short"], default="full", key="rreq",
            format_func={"full": "Full tender text", "short": "Short request"}.get) or "full"
        src_res = res_all if request == "full" or not res_short else res_short
        df = pd.DataFrame([{"Method": NAMES.get(n, n) + (" (live)" if n == LIVE else ""),
                            "value": x.get(metric, 0), "Ihuza": n == LIVE,
                            "MRR": x["MRR"], "Hit@10": x["Hit@10"]}
                           for n, x in src_res.items()])
        title = ("2025 tenders with the real winner in the top 5 "
                 + ("(v3 ranked as in the app)" if V3_LIVE
                    else "(all candidates, unfiltered)")
                 if metric == "Hit@5" else
                 "Top-5 suggestions with no past tenders in the tender's product family")
        base = alt.Chart(df).encode(
            y=alt.Y("Method:N", sort=list(df.Method), title=None,
                    axis=alt.Axis(labelFontSize=13, labelLimit=220)),
            x=alt.X("value:Q", title=None, axis=alt.Axis(format="%", grid=True, tickCount=5)))
        bars = base.mark_bar(cornerRadiusEnd=4, height=24).encode(
            color=alt.condition("datum.Ihuza", alt.value("#0E7C5A"), alt.value("#C9D3CC")),
            tooltip=[alt.Tooltip("Method:N"),
                     alt.Tooltip("value:Q", format=".1%",
                                 title="Hit@5" if metric == "Hit@5" else "Wrong trade"),
                     alt.Tooltip("Hit@10:Q", format=".1%"), alt.Tooltip("MRR:Q", format=".3f")])
        text = base.mark_text(align="left", dx=6, fontSize=13, fontWeight=600,
                              color="#102A26").encode(text=alt.Text("value:Q", format=".1%"))
        st.altair_chart((bars + text).properties(height=240, title=title)
                        .configure_view(strokeWidth=0)
                        .configure_title(fontSize=14, anchor="start", color="#3F5852")
                        .configure_axis(domain=False, gridColor="#E6ECE7", labelColor="#3F5852"),
                        width="stretch")
        with st.expander("Table view", icon=":material/table:"):
            st.dataframe(df.drop(columns="Ihuza").rename(columns={"value": metric}),
                         hide_index=True, width="stretch",
                         column_config={metric: st.column_config.NumberColumn(format="percent"),
                                        "Hit@10": st.column_config.NumberColumn(format="percent")})
    with st.expander("Limits to keep in mind", icon=":material/warning:"):
        st.markdown(f"""
- A rank is an ordering, not a chance of winning. Eligibility, prices, stock and capacity are not checked.
- A winner with no past record cannot be suggested as a supplier ({pct(V.get('cold_start_share_2025'))} of 2025 tenders); *Describe my business* helps such firms find buyers instead.
- History favours established firms; the *Emerging suppliers* view widens the field.
- Business name, district and capacity are not used for ranking.
- Only words in English, French and a short Kinyarwanda list are understood.
- Status of recent tenders is as published in the open-data release; check Umucyo for the current status.
- The AI only suggests; a person decides.
""")

# ---------------------------------------------------------------- tab 4: feedback
if PAGE == "feedback":
    section("Feedback", "Every helpful / not helpful click is stored with the model version. "
            "Comments are visible to administrators only.")
    fb = api.get("/feedback/summary")
    share = f"{pct(fb['helpful'] / fb['total'], 0)} of all" if fb["total"] else ""
    kpis([(f"{fb['total']}", "Feedback items", "", ""),
          (f"{fb['helpful']}", "Marked helpful", share, "lake"),
          (f"{fb['not_helpful']}", "Marked not helpful", "", "clay")])
    if not fb["total"]:
        empty_state("💬", "No feedback yet",
                    "Run a search and click Helpful or Not helpful on a suggestion.")
    with st.expander("Administrator", icon=":material/admin_panel_settings:"):
        token = st.text_input("Admin token", type="password", key="admin_tok",
                              help="Set IHUZA_ADMIN_TOKEN on the server (environment variable "
                                   "or Streamlit secret). Without it, admin data stays closed.")
        if token:
            h = {"X-Admin-Token": token}
            try:
                full_fb = api.get("/feedback/summary", headers=h)
                mon = api.get("/monitoring", headers=h)
                if full_fb["recent_comments"]:
                    st.dataframe(pd.DataFrame(full_fb["recent_comments"]), hide_index=True,
                                 width="stretch")
                rows = pd.DataFrame(api.get("/feedback/export", headers=h))
                if len(rows):
                    st.download_button("Download all feedback (CSV)", rows.to_csv(index=False),
                                       "ihuza_feedback.csv", "text/csv",
                                       icon=":material/download:")
                    st.caption("Save it after each test session: a free host resets the "
                               "feedback file on restart.")
                if mon["requests"]:
                    st.dataframe(pd.DataFrame(mon["requests"]).rename(columns={
                        "endpoint": "Endpoint", "n": "Requests", "avg_ms": "Avg ms",
                        "max_ms": "Max ms", "errors": "Errors"}), hide_index=True,
                        width="stretch")
            except ApiError as e:
                st.warning("Not authorised." if e.status == 403 else str(e.detail))

# ---------------------------------------------------------------- footer (every page)
st.markdown(f"<div class='hz-foot'>{esc(SOURCE)} Non-commercial use. <i>Ihuza</i> means "
            "“to connect” in Kinyarwanda.</div>", unsafe_allow_html=True)
