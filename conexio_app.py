"""Conexio: an inbox of people to reach out to.

A separate front end from app.py. It reuses the scoring and drafting code in Test.py without changing it.
Run with:  streamlit run conexio_app.py
"""
from datetime import date
import math
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st

from Test import (
    DEFAULT_CACHE_PATH,
    DEFAULT_CONTACTS_CSV,
    DEFAULT_INTERACTIONS_CSV,
    MIN_NUDGE_INTERVAL_DAYS,
    ONE_SIDED_DECAY_BOOST,
    REPLY_GRACE_DAYS,
    append_interaction,
    ensure_csv_files,
    generate_draft,
    load_cache,
    load_queue_from_csvs,
    make_clients,
)

st.set_page_config(page_title="Conexio", layout="wide")
ensure_csv_files(DEFAULT_CONTACTS_CSV, DEFAULT_INTERACTIONS_CSV)
if "clients" not in st.session_state:
    try:
        st.session_state.clients = make_clients()
    except Exception:
        st.session_state.clients = None

# ------------------------------------------------------------------
# Plain-language labels for the numbers Test.py works with
# ------------------------------------------------------------------
CLOSENESS = {1: "Just met", 2: "Acquaintance", 3: "Friendly", 4: "Close friend or mentor", 5: "Inner circle"}
RELEVANCE = {1: "Just social", 2: "Nice to keep", 3: "Useful", 4: "Important", 5: "Career-critical"}
PACE = {"Relaxed": 0.02, "Balanced": 0.04, "Actively networking": 0.08}            # base decay rate (lambda_0)
PATIENCE = {"A little": 0.15, "Some": 0.30, "A lot": 0.50}                          # beta: slower fading for close ties
PRIORITY = {"None": 0.0, "Some": 0.20, "Strong": 0.35}                              # gamma: faster nudges for useful ties
# The same scales as phrases for the "why now" sentence
CLOSENESS_PHRASE = {1: "someone you just met", 2: "an acquaintance", 3: "a friend", 4: "a close friend or mentor", 5: "someone in your inner circle"}
RELEVANCE_PHRASE = {1: "mostly social", 2: "nice to keep in touch with", 3: "useful to you", 4: "important to you", 5: "career-critical"}
CLOSENESS_BY_LABEL = {v: k for k, v in CLOSENESS.items()}
RELEVANCE_BY_LABEL = {v: k for k, v in RELEVANCE.items()}


# Poster colour theme: white, black and azure (matches the printed poster)
AZURE = "#1f4e79"
POSTER_CSS = f"""
<style>
.stApp, [data-testid="stHeader"] {{ background-color: #ffffff; color: #000000; }}
[data-testid="stSidebar"] {{ background-color: #eef3f9; }}
.stApp h1, .stApp h2, .stApp h3 {{ color: {AZURE}; }}
.stApp p, .stApp li, .stApp label {{ color: #000000; }}
[data-testid="stMetricValue"], [data-testid="stMetricValue"] p {{ color: {AZURE} !important; }}
/* buttons */
[data-testid="stBaseButton-primary"], [data-testid="stBaseLinkButton-primary"] {{
    background-color: {AZURE} !important; border-color: {AZURE} !important; color: #ffffff !important;
}}
[data-testid="stBaseButton-primary"] p, [data-testid="stBaseLinkButton-primary"] p {{ color: #ffffff !important; }}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseLinkButton-primary"]:hover {{
    background-color: #173b5c !important; border-color: #173b5c !important;
}}
[data-testid="stBaseButton-secondary"]:hover {{ border-color: {AZURE} !important; color: {AZURE} !important; }}
[data-testid="stBaseButton-secondary"]:hover p {{ color: {AZURE} !important; }}
/* tabs */
[data-testid="stTab"][aria-selected="true"], [data-testid="stTab"][aria-selected="true"] p {{ color: {AZURE} !important; }}
[data-testid="stTab"][aria-selected="true"] div[data-rac]:empty {{ background-color: {AZURE} !important; }}
/* sliders */
[data-testid="stSlider"] div[data-rac][style*="translate(-50%, -50%)"] {{ background-color: {AZURE} !important; }}
[data-testid="stSliderThumbValue"], [data-testid="stSliderThumbValue"] p {{ color: {AZURE} !important; border-color: {AZURE} !important; }}
/* slider track: plain light azure instead of the red fill */
[data-testid="stSlider"] div[data-orientation="horizontal"][style*="position: relative"] > div:empty {{ background-image: linear-gradient(#b9cbe0, #b9cbe0) !important; }}
/* toggle switch and selected radio button */
label[data-selected="true"] div:has(> div:empty):not(:has(p)) {{ background-color: {AZURE} !important; border-color: {AZURE} !important; }}
/* cards */
div[data-testid="stVerticalBlock"] {{ border-color: #b9cbe0; }}
</style>
"""
# Five azure shades (light to dark) for the warmth levels, plus gray for the 50% line
POSTER_CURVE_COLORS = ["#a9c3df", "#6f9cc8", "#3f78ad", "#1f4e79", "#0d2a45", "#999999"]


def rhythm_days(closeness: int, relevance: int, s: dict, one_sided: bool = False) -> float:
    """Days between check-ins: the half-life from Test.py's decay formula."""
    c, r = max(1, min(5, int(closeness))), max(1, min(5, int(relevance)))
    rate = s["lambda_0"] * math.exp(-s["beta"] * (c - 1) + s["gamma"] * (r - 1) + (ONE_SIDED_DECAY_BOOST if one_sided else 0))
    return max(math.log(2) / max(rate, 0.001), MIN_NUDGE_INTERVAL_DAYS)


def in_words(days: float) -> str:
    """A rough duration in words: '5 days', '1 week', '3 weeks', '2 months'."""
    if days < 10:
        n, unit = max(1, round(days)), "day"
    elif days < 60:
        n, unit = round(days / 7), "week"
    else:
        n, unit = round(days / 30), "month"
    return f"{n} {unit}" + ("" if n == 1 else "s")


def every(days: float) -> str:
    """'every week' rather than 'every 1 week'."""
    return "every " + in_words(days).removeprefix("1 ")


def never_nudged(closeness: int, relevance: int) -> bool:
    return int(relevance) == 1 and int(closeness) <= 2  # Test.py's rule: not worth maintaining


def why_now(row: pd.Series) -> str:
    """One or two sentences explaining a nudge, in human terms."""
    history = list(row["recent_history"])
    last = history[-1] if history else {}
    note = str(last.get("notes") or "").strip()
    days = int(row["days_since_contact"])
    when = "today" if days == 0 else ("yesterday" if days == 1 else f"{days} days ago")
    parts = [f"You last connected {when}" + (f" ({note.rstrip('.')})." if note else ".")]
    who = CLOSENESS_PHRASE[max(1, min(5, int(row["closeness"])))]
    matters = RELEVANCE_PHRASE[max(1, min(5, int(row["relevance"])))]
    parts.append(f"For {who} who is {matters}, checking in about {every(row['half_life_days'])} keeps things warm.")
    if row["last_mutuality"] == "one_sided" and not row["awaiting_reply"]:
        parts.append(f"You reached out last and haven't heard back in {days} days, so it may be worth a gentle follow-up.")
    return " ".join(parts)


def split_draft(text: str) -> tuple[str, str]:
    if text.startswith("Subject:"):
        first, _, rest = text.partition("\n")
        return first.removeprefix("Subject:").strip(), rest.strip()
    return "Checking in", text.strip()


def load_contacts() -> pd.DataFrame:
    df = pd.read_csv(DEFAULT_CONTACTS_CSV)
    if "relevance" not in df.columns:
        df["relevance"] = df["importance"] if "importance" in df.columns else 3
    df["email"] = (df["email"] if "email" in df.columns else pd.Series("", index=df.index)).astype("string").fillna("")
    return df


def email_for(name: str) -> str:
    df = load_contacts()
    match = df[df["name"].str.strip() == name]
    value = match.iloc[0]["email"] if not match.empty else ""
    return "" if pd.isna(value) else str(value).strip()


def log(name: str, notes: str, mutuality: str, channel: str = "email", when: date | None = None) -> None:
    append_interaction(contact_name=name, checkin_date=when or date.today(), notes=notes, channel=channel, mutuality=mutuality)


# ------------------------------------------------------------------
# Sidebar: the user's outreach style, in words
# ------------------------------------------------------------------
with st.sidebar:
    poster_theme = st.toggle("Poster colours (white · black · azure)", value=False,
                             help="Switch between Streamlit's default colours and the poster's colour scheme.")
    st.header("Your outreach style")
    pace = st.select_slider("Overall pace", options=list(PACE), value="Balanced",
                            help="How often Conexio suggests reaching out, across everyone.")
    patience = st.select_slider("Give close friends more room", options=list(PATIENCE), value="Some",
                                help="How much longer Conexio waits before nudging you about people you're close to.")
    priority = st.select_slider("Prioritise people who matter for your career", options=list(PRIORITY), value="Some",
                                help="How much sooner Conexio nudges you about important connections.")
    with st.expander("Date"):
        as_of = st.date_input("Show the inbox as of", value=date.today())

settings = {"lambda_0": PACE[pace], "beta": PATIENCE[patience], "gamma": PRIORITY[priority]}
queue = load_queue_from_csvs(DEFAULT_CONTACTS_CSV, DEFAULT_INTERACTIONS_CSV, as_of=as_of,
                             lambda_0=settings["lambda_0"], beta_closeness=settings["beta"], gamma_relevance=settings["gamma"])

if poster_theme:
    st.markdown(POSTER_CSS, unsafe_allow_html=True)

st.title("Conexio")
inbox_tab, people_tab, rhythm_tab = st.tabs(["Inbox", "People", "How Conexio decides"])

# ------------------------------------------------------------------
# Inbox: one card per person who is due
# ------------------------------------------------------------------
with inbox_tab:
    if queue.empty:
        st.info("No one here yet. Add people in the People tab.")
    else:
        due = queue[queue["is_due"] & ~queue["is_abandoned"]]
        waiting = queue[(queue["last_mutuality"] == "one_sided") & ~queue["is_abandoned"]]
        paused = queue[queue["is_abandoned"]]
        m1, m2, m3 = st.columns(3)
        m1.metric("Reach out to", len(due))
        m2.metric("Waiting on a reply", len(waiting))
        m3.metric("Paused (no reply twice)", len(paused))

        if due.empty:
            st.success("You're all caught up.")
        for _, row in due.iterrows():
            name, cid = row["name"], int(row["contact_id"])
            draft_key = f"draft_{cid}"
            with st.container(border=True):
                head, tag = st.columns([4, 2])
                head.subheader(name)
                tag.caption(f"{CLOSENESS.get(max(1, min(5, int(row['closeness']))))} · {RELEVANCE.get(int(row['relevance']))}"
                            + (f"\n\nMet: {row['how_we_met']}" if row["how_we_met"] else ""))
                st.write(why_now(row))

                b1, b2, _ = st.columns([1, 1, 3])
                if b1.button("Draft message", key=f"gen_{cid}", type="primary"):
                    with st.spinner("Drafting..."):
                        text, cached, fallback = generate_draft(row, st.session_state.clients,
                                                                load_cache(Path(DEFAULT_CACHE_PATH)), Path(DEFAULT_CACHE_PATH))
                    st.session_state[draft_key] = text
                    if fallback:
                        st.warning("Couldn't reach the AI model, so this is a simple template. Check your API key.")
                if b2.button("They replied", key=f"reply_{cid}", help="Log a reply from them. This resets the clock."):
                    log(name, "They replied", "mutual")
                    st.toast(f"Logged a reply from {name}.")
                    st.rerun()

                if draft_key in st.session_state:
                    subject, body = split_draft(st.session_state[draft_key])
                    subject = st.text_input("Subject", value=subject, key=f"subj_{cid}")
                    body = st.text_area("Message (edit it so it sounds like you)", value=body, height=170, key=f"body_{cid}")
                    st.caption(f"{len(body.split())} words. Check every detail against what you actually discussed before sending.")
                    c1, c2, c3 = st.columns([1.3, 1, 1.3])
                    mailto = f"mailto:{quote(email_for(name))}?subject={quote(subject)}&body={quote(body)}"
                    c1.link_button("Open in email", mailto, type="primary")
                    with c2.popover("Copy text"):
                        st.code(f"{subject}\n\n{body}", language=None)
                    if c3.button("I sent it", key=f"sent_{cid}", help="Log the message. It counts as unanswered until they reply."):
                        log(name, f"Sent: {subject}", "one_sided")
                        del st.session_state[draft_key]
                        st.toast(f"Logged your message to {name}.")
                        st.rerun()

        later = queue[~queue["is_due"] & ~queue["is_abandoned"]]
        if not later.empty:
            with st.expander(f"Not due yet ({len(later)})"):
                for _, row in later.iterrows():
                    left = max(0, round(row["half_life_days"] - row["days_since_contact"]))
                    if row["awaiting_reply"]:
                        d = int(row["days_since_contact"])
                        ago = "today" if d == 0 else ("yesterday" if d == 1 else f"{d} days ago")
                        st.write(f"**{row['name']}**: you messaged them {ago}. "
                                 f"Waiting for a reply (day {int(row['days_since_contact']) + 1} of {REPLY_GRACE_DAYS}).")
                    elif never_nudged(row["closeness"], row["relevance"]):
                        st.write(f"**{row['name']}**: Conexio won't nudge you about this one ({CLOSENESS[int(max(1, min(5, row['closeness'])))].lower()}, {RELEVANCE[int(row['relevance'])].lower()}).")
                    else:
                        st.write(f"**{row['name']}**: next check-in in about {in_words(left) if left else 'a day'}.")
        if not paused.empty:
            with st.expander(f"Paused ({len(paused)})"):
                st.caption("You've reached out twice without a reply, so Conexio has stopped nudging you. If they get back to you, log it here.")
                for _, row in paused.iterrows():
                    p1, p2 = st.columns([4, 1])
                    p1.write(f"**{row['name']}**: last message {int(row['days_since_contact'])} days ago")
                    if p2.button("They replied", key=f"unpause_{int(row['contact_id'])}"):
                        log(row["name"], "They replied", "mutual")
                        st.rerun()

# ------------------------------------------------------------------
# People: add and edit contacts, log conversations
# ------------------------------------------------------------------
with people_tab:
    st.subheader("Your people")
    st.caption("Edit any cell, add a row at the bottom for someone new, then save.")
    contacts = load_contacts()
    view = pd.DataFrame({
        "contact_id": contacts["contact_id"],
        "Name": contacts["name"],
        "How you met": contacts["how_we_met"].fillna(""),
        "Email": contacts["email"],
        "How close are you?": [CLOSENESS[max(1, min(5, int(c)))] for c in contacts["closeness"]],
        "How much do they matter?": [RELEVANCE[max(1, min(5, int(r)))] for r in contacts["relevance"]],
    })
    view["Check in"] = [
        "never (low priority)" if never_nudged(CLOSENESS_BY_LABEL[c], RELEVANCE_BY_LABEL[r])
        else every(rhythm_days(CLOSENESS_BY_LABEL[c], RELEVANCE_BY_LABEL[r], settings))
        for c, r in zip(view["How close are you?"], view["How much do they matter?"])
    ]
    edited = st.data_editor(
        view, num_rows="dynamic", hide_index=True, width="stretch", key="people_editor",
        column_config={
            "contact_id": None,
            "Name": st.column_config.TextColumn(required=True),
            "How close are you?": st.column_config.SelectboxColumn(options=list(CLOSENESS.values()), required=True, default="Acquaintance"),
            "How much do they matter?": st.column_config.SelectboxColumn(options=list(RELEVANCE.values()), required=True, default="Useful"),
            "Check in": st.column_config.TextColumn(disabled=True),
        },
    )
    if st.button("Save changes", type="primary"):
        rows = edited.dropna(subset=["Name"])
        rows = rows[rows["Name"].astype(str).str.strip() != ""].copy()
        next_id = int(pd.to_numeric(contacts["contact_id"]).max()) + 1 if not contacts.empty else 1
        ids = []
        for cid in rows["contact_id"]:
            if pd.isna(cid):
                ids.append(next_id)
                next_id += 1
            else:
                ids.append(int(cid))
        out = pd.DataFrame({
            "contact_id": ids,
            "name": rows["Name"].astype(str).str.strip(),
            "how_we_met": rows["How you met"].fillna(""),
            "closeness": rows["How close are you?"].map(CLOSENESS_BY_LABEL).fillna(2).astype(int),
            "relevance": rows["How much do they matter?"].map(RELEVANCE_BY_LABEL).fillna(3).astype(int),
            "email": rows["Email"].fillna(""),
        })
        out.to_csv(DEFAULT_CONTACTS_CSV, index=False)
        st.success(f"Saved {len(out)} people.")
        st.rerun()

    st.divider()
    st.subheader("Log a conversation")
    st.caption("New people show up in the inbox once you've logged at least one conversation with them.")
    with st.form("log_form", clear_on_submit=True):
        names = load_contacts()["name"].tolist()
        f1, f2, f3 = st.columns(3)
        who = f1.selectbox("With", names)
        when = f2.date_input("When", value=date.today())
        channel = f3.selectbox("Where", ["in_person", "email", "linkedin", "text", "call", "slack", "other"])
        direction = st.radio("How did it go?", ["We talked (both ways)", "I reached out, no reply yet", "They reached out to me"], horizontal=True)
        notes = st.text_input("What did you talk about?", placeholder="e.g. She mentioned applying to grad school in Chicago")
        if st.form_submit_button("Log it") and who:
            mutuality = "one_sided" if direction.startswith("I reached out") else "mutual"
            log(who, notes, mutuality, channel=channel, when=when)
            st.success(f"Logged a conversation with {who}.")
            st.rerun()

# ------------------------------------------------------------------
# How Conexio decides: the rhythm in words, plus the fading curves
# ------------------------------------------------------------------
with rhythm_tab:
    st.subheader("How often Conexio suggests reaching out")
    st.caption("Based on your outreach style in the sidebar. A connection fades a little every day you don't talk; "
               "Conexio nudges you when it has faded halfway.")
    table = pd.DataFrame(
        {RELEVANCE[r]: ["never" if never_nudged(c, r) else every(rhythm_days(c, r, settings)) for c in CLOSENESS]
         for r in RELEVANCE},
        index=[CLOSENESS[c] for c in CLOSENESS],
    )
    table.index.name = "How close ↓ / How much they matter →"
    st.dataframe(table, width="stretch")

    st.subheader("How a connection fades")
    show_for = st.select_slider("Show for people who are", options=list(RELEVANCE.values()), value="Useful")
    r = RELEVANCE_BY_LABEL[show_for]
    days = list(range(0, 181, 2))
    curves = pd.DataFrame(
        {CLOSENESS[c]: [round(100 * 0.5 ** (d / rhythm_days(c, r, settings)), 1) for d in days] for c in CLOSENESS},
        index=pd.Index(days, name="Days since you last talked"),
    )
    curves["Nudge point (50%)"] = 50
    st.line_chart(curves, y_label="Connection strength (%)", color=POSTER_CURVE_COLORS if poster_theme else None)
    st.caption(f"Conexio never suggests contacting the same person more often than every {MIN_NUDGE_INTERVAL_DAYS} days. "
               f"A message counts as unanswered only after {REPLY_GRACE_DAYS} days with no reply; then the connection fades a bit "
               "faster, so the follow-up nudge comes sooner. After two unanswered messages in a row, Conexio stops nudging you "
               "about that person. Both limits come from real email behaviour (the Enron dataset): coworkers emailed about every "
               "8 days, and 94.5% of replies arrived within a week.")
