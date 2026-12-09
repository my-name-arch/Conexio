import argparse
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import os
import time
import anthropic
from dotenv import load_dotenv
from google import genai
from google.genai import types
import pandas as pd
from pydantic import BaseModel, Field
from tenacity import retry, stop_after_attempt, wait_exponential

load_dotenv()

DEFAULT_CONTACTS_CSV = Path("contacts.csv")
DEFAULT_INTERACTIONS_CSV = Path("interactions.csv")
DEFAULT_CACHE_PATH = Path(".drafts_cache.json")
DEFAULT_AS_OF = date(2026, 11, 27)

# Tried in order: Claude Haiku first (fast, paid key), then Gemini as a fallback.
# gemini-2.5-flash and gemini-2.0-flash are no longer available to new Gemini keys.
CANDIDATE_MODELS = [
    "claude-haiku-5-5",
    "gemini-3.5-flash",
]
CLAUDE_EFFORT = "low"  # short emails don't need much thinking; "low" keeps drafts fast and cheap
TRANSIENT_MARKERS = ("503", "404", "UNAVAILABLE", "NOT_FOUND")

LAMBDA_0 = 0.04
BETA_CLOSENESS = 0.30
GAMMA_RELEVANCE = 0.20
HALF_LIFE_THRESHOLD = 0.50
ONE_SIDED_DECAY_BOOST = 0.25
MAX_UNRECIPROCATED = 2
# Calibrated against Enron email headers (see enron/): 94.5% of replies arrive within 7 days, so a message
# only counts as unanswered after a 7-day grace period. Colleagues there emailed about every 8 days, so
# Conexio never suggests contacting the same person more often than every 14 days.
REPLY_GRACE_DAYS = 7
MIN_NUDGE_INTERVAL_DAYS = 14

POLICY_REGIMES: dict[str, tuple[float, float, float]] = {
    "baseline": (0.04, 0.30, 0.50),
    "aggressive_networking": (0.08, 0.30, 0.50),
    "relaxed_personal": (0.02, 0.50, 0.50),
}

# Version C from the prompt experiment (RESULTS.md): cut invented details in drafts from 72% to 21%.
LLM_SYSTEM_INSTRUCTION = """You draft concise, genuine check-in emails from Dooley.

Tone Guidelines:
- Closeness 1-2 (Mentors / Industry / Weak ties): Respectful, concise, intellectually curious. Acknowledge their time is valuable.
- Closeness 3-5 (Peers / Classmates / Friends): Warm, casual, collegial. Sound like a real college senior emailing a peer ("Hey [Name]", natural punctuation, zero corporate jargon).

Content Rules:
- NEVER use generic filler
- NEVER state time elapsed since last contact.
- Refer to one specific thing from the history in your own words. Do not add new context that is not in the history.
- End with ONE specific, easy-to-answer question about their project, grad school, or current focus. Avoid open-ended burdens like "let me know when you have time to catch up."
- Do not invent facts, meetings, or details not present in the provided history.
- Respect whether interactions were mutual or one-sided (unanswered); do not assume a reply when the latest touchpoint was one-sided.
- Say why you are reaching out in one sentence, using only what is in the history (for example, to follow up on what you discussed).
- Mention only the one or two notes most worth following up on.
- Keep the email body under 60 words.
- NEVER say the sender did, started, read, applied to, finished, decided or is working on anything unless the history says so. If a note records a suggestion or plan, you may thank them for it or ask about it, but do not claim it was acted on.
- Do not add personal details, feelings about specific events, or physical details that are not in the history."""

STARTER_CONTACTS = [
    {"contact_id": 1, "name": "Jordan Rivera", "how_we_met": "Data science meetup", "closeness": 2, "relevance": 4},
    {"contact_id": 2, "name": "Elena Garcia", "how_we_met": "Stats study group", "closeness": 3, "relevance": 3},
    {"contact_id": 3, "name": "Priya Nair", "how_we_met": "Summer internship cohort", "closeness": 4, "relevance": 5},
    {"contact_id": 4, "name": "Hannah Morales", "how_we_met": "Industry speaker Q&A", "closeness": 1, "relevance": 5},
    {"contact_id": 5, "name": "Liam Chen", "how_we_met": "Capstone project team", "closeness": 5, "relevance": 5},
    {"contact_id": 6, "name": "Tessa Lind", "how_we_met": "Close college friend", "closeness": 5, "relevance": 2},
    {"contact_id": 7, "name": "Samir Patel", "how_we_met": "Mutual friend intro", "closeness": 1, "relevance": 2},
    {"contact_id": 8, "name": "Bret Jackson", "how_we_met": "Alumni networking panel", "closeness": 1, "relevance": 4},
    {"contact_id": 9, "name": "Max Robben", "how_we_met": "Jazz combo / campus group", "closeness": 5, "relevance": 2},
    {"contact_id": 10, "name": "Luke Morris", "how_we_met": "College friend group", "closeness": 5, "relevance": 2},
    {"contact_id": 11, "name": "Devon Brooks", "how_we_met": "Previous campus workshop", "closeness": 3, "relevance": 3},
]

STARTER_INTERACTIONS = [
    {"interaction_id": 101, "contact_id": 1, "date": "2026-05-10", "channel": "in_person", "mutuality": "mutual", "notes": "Met at Twin Cities data meetup; discussed transit open data"},
    {"interaction_id": 102, "contact_id": 1, "date": "2026-08-15", "channel": "email", "mutuality": "one_sided", "notes": "Talked about transit data pipelines and grad school plans"},
    {"interaction_id": 103, "contact_id": 2, "date": "2026-06-01", "channel": "in_person", "mutuality": "mutual", "notes": "Formed study group for applied stats"},
    {"interaction_id": 104, "contact_id": 2, "date": "2026-09-05", "channel": "email", "mutuality": "mutual", "notes": "Compared notes on regression models and capstone ideas"},
    {"interaction_id": 105, "contact_id": 3, "date": "2026-08-10", "channel": "slack", "mutuality": "mutual", "notes": "Finished internship presentations"},
    {"interaction_id": 106, "contact_id": 3, "date": "2026-10-20", "channel": "email", "mutuality": "one_sided", "notes": "Working on analytics tooling; mentioned sharing resources"},
    {"interaction_id": 107, "contact_id": 4, "date": "2026-10-11", "channel": "linkedin", "mutuality": "one_sided", "notes": "Discussed analytics consulting career paths after speaker panel"},
    {"interaction_id": 108, "contact_id": 4, "date": "2026-10-30", "channel": "in_person", "mutuality": "mutual", "notes": "Followed up on analytics consulting career paths and grad school options"},
    {"interaction_id": 109, "contact_id": 5, "date": "2026-11-01", "channel": "in_person", "mutuality": "mutual", "notes": "Coordinated pipeline milestones and project scope"},
    {"interaction_id": 110, "contact_id": 5, "date": "2026-08-05", "channel": "in_person", "mutuality": "mutual", "notes": "Reviewed project milestones and discussed data visualization options"},
    {"interaction_id": 111, "contact_id": 6, "date": "2026-11-05", "channel": "in_person", "mutuality": "mutual", "notes": "Quick coffee catch-up between classes"},
    {"interaction_id": 112, "contact_id": 7, "date": "2026-11-10", "channel": "in_person", "mutuality": "mutual", "notes": "Brief coffee chat about entry-level roles"},
    {"interaction_id": 113, "contact_id": 8, "date": "2026-11-24", "channel": "linkedin", "mutuality": "one_sided", "notes": "Asked about data engineering team structure"},
    {"interaction_id": 114, "contact_id": 9, "date": "2026-11-24", "channel": "in_person", "mutuality": "mutual", "notes": "Rehearsal and weekend plans"},
    {"interaction_id": 115, "contact_id": 10, "date": "2026-11-24", "channel": "in_person", "mutuality": "mutual", "notes": "Caught up on classes and apartment life"},
    {"interaction_id": 116, "contact_id": 11, "date": "2026-11-25", "channel": "in_person", "mutuality": "mutual", "notes": "Talked about SQL workflows and summer plans"},
]


class OutreachDraft(BaseModel):
    subject: str = Field(description="Clear, 3 to 6 word email subject line that reflects the emails content")
    body: str = Field(description="Complete email text including greeting, body, and sign-off (from Dooley), under 60 words")
    tone_rationale: str = Field(description="Brief 3 to 6 word description of the tone applied")


# ==========================================
# 1. Decay & Overdue Ratio Scoring
# ==========================================

def normalize_mutuality(value: str | None, channel: str = "") -> str:
    if value is not None and not pd.isna(value):
        cleaned = str(value).strip().lower().replace("-", "_").replace(" ", "_")
        if cleaned in {"one_sided", "onesided", "unanswered", "outbound"}:
            return "one_sided"
        if cleaned in {"mutual", "reciprocal", "two_way", "twoway"}:
            return "mutual"
    return "mutual" if str(channel).strip().lower() == "in_person" else "one_sided"


def count_trailing_unreciprocated(history_records: list[dict]) -> int:
    count = 0
    for item in reversed(history_records):
        mut = normalize_mutuality(
            item.get("mutuality") if "mutuality" in item else item.get("mutual or reciprical"),
            item.get("channel", ""),
        )
        if mut == "one_sided":
            count += 1
        else:
            break
    return count


def compute_urgency(
    days_since: int,
    closeness: int,
    relevance: int,
    consecutive_one_sided: int = 0,
    last_mutuality: str = "mutual",
    lambda_0: float = LAMBDA_0,
    beta_closeness: float = BETA_CLOSENESS,
    gamma_relevance: float = GAMMA_RELEVANCE,
    decay_threshold: float = HALF_LIFE_THRESHOLD,
    max_unreciprocated: int = MAX_UNRECIPROCATED,
    min_interval_days: float = MIN_NUDGE_INTERVAL_DAYS,
) -> tuple[float, float, float, float, bool, bool]:
    c = max(1, min(5, int(closeness)))
    rel = max(1, min(5, int(relevance)))
    elapsed = max(0, int(days_since))
    streak = max(0, int(consecutive_one_sided))

    is_abandoned = streak >= max_unreciprocated
    mutuality_boost = ONE_SIDED_DECAY_BOOST if normalize_mutuality(last_mutuality) == "one_sided" else 0.0

    net_exponent = -beta_closeness * (c - 1) + gamma_relevance * (rel - 1) + mutuality_boost
    decay_rate = round(max(0.001, lambda_0 * math.exp(net_exponent)), 4)
    half_life_days = round(max(math.log(2) / decay_rate, float(min_interval_days)), 4)  # never nudge more often than the floor
    decay_fraction = round(1.0 - math.exp(-decay_rate * elapsed), 4)
    overdue_ratio = round(elapsed / half_life_days, 4)

    is_due = (
        (overdue_ratio >= (decay_threshold / 0.50))
        and not (rel == 1 and c <= 2)
        and not is_abandoned
    )

    return decay_rate, half_life_days, decay_fraction, overdue_ratio, is_due, is_abandoned


# ==========================================
# 2. Cache & LLM Generation
# ==========================================

def load_cache(cache_path: Path) -> dict:
    if not cache_path.exists():
        return {}
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def build_prompt_with_history(row: pd.Series) -> str:
    how_we_met = "" if pd.isna(row["how_we_met"]) else str(row["how_we_met"]).strip()
    recent_history = row.get("recent_history") or []
    history_lines = []
    for item in recent_history:
        mut = normalize_mutuality(
            item.get("mutuality") if "mutuality" in item else item.get("mutual or reciprical"),
            item.get("channel", ""),
        )
        note_text = "" if pd.isna(item.get("notes")) else str(item.get("notes")).strip() or "No notes"
        history_lines.append(f"- [{item.get('date', '')} via {item.get('channel', '')}, {mut}] {note_text}")

    history_block = "\n".join(history_lines) if history_lines else "- None recorded"
    last_mut = normalize_mutuality(row.get("last_mutuality"), "")

    return (
        f"Recipient name: {str(row['name']).strip()}\n"
        f"How we met: {how_we_met or 'not specified'}\n"
        f"Closeness (1-5): {int(row['closeness'])}\n"
        f"Relevance (1-5): {int(row['relevance'])}\n"
        f"Most recent interaction type: {last_mut}\n"
        f"Recent interactions (oldest to newest):\n{history_block}\n"
    )


def make_clients() -> dict:
    """One client per provider whose API key is set in .env; None for a provider without a key."""
    return {
        "anthropic": anthropic.Anthropic() if os.getenv("ANTHROPIC_API_KEY") else None,
        "gemini": genai.Client(api_key=os.getenv("GEMINI_API_KEY")) if os.getenv("GEMINI_API_KEY") else None,
    }


def _call_claude_api(client, model_name: str, prompt: str) -> OutreachDraft:
    """Structured draft from Claude. The SDK retries rate limits and server errors itself (2 retries)."""
    response = client.messages.parse(
        model=model_name,
        max_tokens=4000,  # room for the model's thinking plus a short email
        system=LLM_SYSTEM_INSTRUCTION,
        messages=[{"role": "user", "content": prompt}],
        output_format=OutreachDraft,
        output_config={"effort": CLAUDE_EFFORT},
    )
    if response.stop_reason == "refusal":
        raise RuntimeError(f"refusal: Claude declined this request ({response.stop_details})")
    if response.parsed_output is None:
        raise ValueError(f"schema: no valid OutreachDraft in the response (stop_reason={response.stop_reason})")
    return response.parsed_output


def call_model(clients: dict, model_name: str, prompt: str) -> OutreachDraft:
    """Send the prompt to whichever provider serves model_name."""
    provider = "anthropic" if model_name.startswith("claude") else "gemini"
    client = (clients or {}).get(provider)
    if client is None:
        raise RuntimeError(f"no API key for {provider} (needed for {model_name})")
    if provider == "anthropic":
        return _call_claude_api(client, model_name, prompt)
    return _call_gemini_api(client, model_name, prompt)


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=2, min=2, max=10), reraise=True)
def _call_gemini_api(client, model_name: str, prompt: str) -> OutreachDraft:
    response = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=LLM_SYSTEM_INSTRUCTION,
            temperature=0.7,
            response_mime_type="application/json",
            response_schema=OutreachDraft,
        ),
    )
    return OutreachDraft.model_validate_json(response.text)


def generate_draft(row: pd.Series, clients: dict, cache: dict, cache_path: Path) -> tuple[str, bool, bool]:
    """Return (formatted_draft_text, is_cached, is_fallback)."""
    first_name = str(row["name"]).strip().split()[0]
    prompt = build_prompt_with_history(row)

    prompt_signature = hashlib.sha256(
        f"{LLM_SYSTEM_INSTRUCTION}\n---\n{prompt}".encode("utf-8")
    ).hexdigest()[:16]

    cache_key = f"{str(row['name']).strip()}::{prompt_signature}"

    if cache_key in cache:
        cached = cache[cache_key]
        return f"Subject: {cached['subject']}\n\n{cached['body']}", True, False

    context_topic = str(row.get("how_we_met") or "").strip() or "our earlier conversation"
    fallback_draft = (
        f"Subject: Quick check-in\n\n"
        f"Hi {first_name},\n\n"
        f"I was thinking back to {context_topic} and wanted to check in. "
        f"What are you focused on right now?\n\n"
        f"Best,\nDooley"
    )

    if not clients or not any(clients.values()):
        return fallback_draft, False, True

    last_error: Exception | None = None

    for model_name in CANDIDATE_MODELS:
        try:
            draft: OutreachDraft = call_model(clients, model_name, prompt)
            formatted = f"Subject: {draft.subject}\n\n{draft.body}"
            cache[cache_key] = draft.model_dump()
            try:
                cache_path.write_text(json.dumps(cache, indent=2), encoding="utf-8")
            except Exception:
                pass
            return formatted, False, False
        except Exception as exc:
            last_error = exc
            continue

    print(f"Warning: Model calls failed for {row['name']} ({last_error}). Using fallback draft.")
    return fallback_draft, False, True


# ==========================================
# 3. CSV Data & Queue Operations
# ==========================================

def ensure_csv_files(contacts_path: Path, interactions_path: Path) -> None:
    if not contacts_path.exists():
        pd.DataFrame(STARTER_CONTACTS).to_csv(contacts_path, index=False)
        print(f"Created starter contacts CSV at {contacts_path} with {len(STARTER_CONTACTS)} contacts.")

    if not interactions_path.exists():
        pd.DataFrame(STARTER_INTERACTIONS).to_csv(interactions_path, index=False)
        print(f"Created starter interactions CSV at {interactions_path} with {len(STARTER_INTERACTIONS)} interactions.")


def load_queue_from_csvs(
    contacts_path: Path = DEFAULT_CONTACTS_CSV,
    interactions_path: Path = DEFAULT_INTERACTIONS_CSV,
    as_of: date = DEFAULT_AS_OF,
    lambda_0: float = LAMBDA_0,
    beta_closeness: float = BETA_CLOSENESS,
    gamma_relevance: float = GAMMA_RELEVANCE,
    decay_threshold: float = HALF_LIFE_THRESHOLD,
) -> pd.DataFrame:
    contacts_df = pd.read_csv(contacts_path)
    interactions_df = pd.read_csv(interactions_path)
    if interactions_df.empty:
        return pd.DataFrame()

    has_relevance = "relevance" in contacts_df.columns
    has_importance = "importance" in contacts_df.columns

    if "mutuality" not in interactions_df.columns:
        legacy_col = "mutual or reciprical" if "mutual or reciprical" in interactions_df.columns else None
        interactions_df["mutuality"] = [
            normalize_mutuality(r[legacy_col] if legacy_col else None, r.get("channel", ""))
            for _, r in interactions_df.iterrows()
        ]
    else:
        interactions_df["mutuality"] = [
            normalize_mutuality(r.get("mutuality"), r.get("channel", ""))
            for _, r in interactions_df.iterrows()
        ]

    interactions_df["date"] = pd.to_datetime(interactions_df["date"]).dt.date
    interactions_df = interactions_df.sort_values(["contact_id", "date", "interaction_id"])

    rows = []
    for _, c in contacts_df.iterrows():
        c_id = int(c["contact_id"])
        history = interactions_df[interactions_df["contact_id"] == c_id]
        if history.empty:
            continue

        if has_relevance and pd.notna(c["relevance"]):
            rel_val = int(c["relevance"])
        elif has_importance and pd.notna(c["importance"]):
            rel_val = int(c["importance"])
        else:
            rel_val = 3

        history_records = history[["date", "channel", "mutuality", "notes"]].to_dict("records")
        last_entry = history.iloc[-1]
        last_contact_date = last_entry["date"]
        last_mutuality = normalize_mutuality(last_entry.get("mutuality"), last_entry.get("channel", ""))
        days_since = max(0, (as_of - last_contact_date).days)
        # A one-sided message sent within the grace period is still awaiting a reply, not unanswered yet.
        awaiting_reply = last_mutuality == "one_sided" and days_since < REPLY_GRACE_DAYS
        settled = history_records[:-1] if awaiting_reply else history_records
        consecutive_unanswered = count_trailing_unreciprocated(settled)
        scoring_mutuality = "mutual" if awaiting_reply else last_mutuality

        rate, half_life_days, decay_fraction, overdue_ratio, is_due, is_abandoned = compute_urgency(
            days_since=days_since,
            closeness=int(c["closeness"]),
            relevance=rel_val,
            consecutive_one_sided=consecutive_unanswered,
            last_mutuality=scoring_mutuality,
            lambda_0=lambda_0,
            beta_closeness=beta_closeness,
            gamma_relevance=gamma_relevance,
            decay_threshold=decay_threshold,
        )

        rows.append({
            "contact_id": c_id,
            "name": str(c["name"]).strip(),
            "how_we_met": "" if pd.isna(c["how_we_met"]) else str(c["how_we_met"]).strip(),
            "closeness": int(c["closeness"]),
            "relevance": rel_val,
            "last_contact": last_contact_date.isoformat(),
            "last_mutuality": last_mutuality,  # as logged; the prompt uses this so drafts never assume a reply
            "awaiting_reply": awaiting_reply,
            "consecutive_unanswered": consecutive_unanswered,
            "days_since_contact": days_since,
            "half_life_days": half_life_days,
            "decay_rate": rate,
            "decay_fraction": decay_fraction,
            "overdue_ratio": overdue_ratio,
            "is_due": is_due,
            "is_abandoned": is_abandoned,
            "recent_history": history_records,
        })

    if not rows:
        return pd.DataFrame()
    return (
        pd.DataFrame(rows)
        .sort_values(["is_due", "relevance", "overdue_ratio"], ascending=[False, False, False])
        .reset_index(drop=True)
    )


def run_sensitivity_comparison(
    contacts_path: Path = DEFAULT_CONTACTS_CSV,
    interactions_path: Path = DEFAULT_INTERACTIONS_CSV,
    as_of: date = DEFAULT_AS_OF,
) -> pd.DataFrame:
    merged: pd.DataFrame | None = None

    for regime_name, (l0, beta, thresh) in POLICY_REGIMES.items():
        df = load_queue_from_csvs(contacts_path, interactions_path, as_of, l0, beta, GAMMA_RELEVANCE, thresh)
        sub = df[["contact_id", "name", "closeness", "relevance", "days_since_contact", "half_life_days", "overdue_ratio", "is_due", "is_abandoned"]].rename(
            columns={
                "half_life_days": f"{regime_name}_t50",
                "overdue_ratio": f"{regime_name}_overdue",
                "is_due": f"{regime_name}_due",
                "is_abandoned": f"{regime_name}_abandoned",
            }
        )
        merged = sub if merged is None else merged.merge(
            sub[["contact_id", f"{regime_name}_t50", f"{regime_name}_overdue", f"{regime_name}_due", f"{regime_name}_abandoned"]],
            on="contact_id",
        )

    return pd.DataFrame() if merged is None else merged.sort_values("baseline_overdue", ascending=False).reset_index(drop=True)


def append_interactions_batch(
    contact_name: str,
    interactions: list[dict],
    contacts_path: Path = DEFAULT_CONTACTS_CSV,
    interactions_path: Path = DEFAULT_INTERACTIONS_CSV,
    dry_run: bool = False,
) -> bool:
    contacts_df = pd.read_csv(contacts_path)
    matches = contacts_df[contacts_df["name"].str.strip().str.lower() == contact_name.strip().lower()]
    if matches.empty:
        return False
    if dry_run:
        return True

    c_id = int(matches.iloc[0]["contact_id"])
    interactions_df = pd.read_csv(interactions_path)
    next_id = int(interactions_df["interaction_id"].max()) + 1 if not interactions_df.empty else 101

    new_rows = []
    for item in interactions:
        checkin_date = item.get("date")
        d_str = checkin_date.isoformat() if isinstance(checkin_date, (date, pd.Timestamp)) else str(checkin_date).strip()
        channel_str = str(item.get("channel", "email")).strip() or "email"
        mut_str = normalize_mutuality(item.get("mutuality"), channel_str)
        new_rows.append({
            "interaction_id": next_id,
            "contact_id": c_id,
            "date": d_str,
            "channel": channel_str,
            "mutuality": mut_str,
            "notes": "" if item.get("notes") is None else str(item.get("notes")).strip(),
        })
        next_id += 1

    pd.concat([interactions_df, pd.DataFrame(new_rows)], ignore_index=True).to_csv(interactions_path, index=False)
    return True


def append_interaction(
    contact_name: str,
    checkin_date: date,
    notes: str | None = None,
    channel: str = "email",
    mutuality: str | None = None,
    contacts_path: Path = DEFAULT_CONTACTS_CSV,
    interactions_path: Path = DEFAULT_INTERACTIONS_CSV,
    dry_run: bool = False,
) -> bool:
    return append_interactions_batch(
        contact_name=contact_name,
        interactions=[{"date": checkin_date, "channel": channel, "mutuality": mutuality, "notes": notes or ""}],
        contacts_path=contacts_path,
        interactions_path=interactions_path,
        dry_run=dry_run,
    )


def export_queue_csv(queue_df: pd.DataFrame, out_path: Path) -> None:
    if queue_df.empty:
        pd.DataFrame().to_csv(out_path, index=False)
        return
    export_cols = [
        "contact_id",
        "name",
        "how_we_met",
        "closeness",
        "relevance",
        "last_contact",
        "last_mutuality",
        "consecutive_unanswered",
        "days_since_contact",
        "half_life_days",
        "decay_rate",
        "decay_fraction",
        "overdue_ratio",
        "is_due",
        "is_abandoned",
    ]
    queue_df[export_cols].to_csv(out_path, index=False)


def export_drafts_to_file(draft_records: list[dict], out_path: Path, as_of: date) -> None:
    lines = [
        f"=== Outreach Drafts Review ({as_of.isoformat()}) ===",
        f"Total Contacts Due: {len(draft_records)}",
        "=" * 50,
        "",
    ]
    for item in draft_records:
        lines.extend([
            (
                f"[{item['index']}] {item['name']} | Closeness: {item['closeness']} | "
                f"Relevance: {item['relevance']} | Half-Life: {item['half_life_days']:.4f}d | "
                f"Overdue Ratio: {item['overdue_ratio']:.4f}x"
            ),
            "-" * 50,
            item["draft"],
            "\n" + "=" * 50 + "\n",
        ])
    out_path.write_text("\n".join(lines), encoding="utf-8")


# ==========================================
# 4. CLI Entry Point
# ==========================================

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Relationship outreach queue and draft generator.")
    parser.add_argument("--contacts-csv", type=Path, default=DEFAULT_CONTACTS_CSV)
    parser.add_argument("--interactions-csv", type=Path, default=DEFAULT_INTERACTIONS_CSV)
    parser.add_argument("--as-of", type=str, default=DEFAULT_AS_OF.isoformat())
    parser.add_argument("--due-only", action="store_true")
    parser.add_argument("--contact", type=str, default=None)
    parser.add_argument("--limit", type=int, default=None, help="Cap number of due contacts drafted (top-K by priority)")
    parser.add_argument("--check-in", type=str, default=None)
    parser.add_argument("--note", type=str, action="append", default=None, help="Interaction note (can be passed multiple times)")
    parser.add_argument("--channel", type=str, default="email")
    parser.add_argument("--mutuality", type=str, default=None, help="Interaction mutuality ('mutual' or 'one_sided')")
    parser.add_argument("--sensitivity", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--export-queue", type=Path, default=None, help="Export ranked queue table (with half_life_days) to CSV")
    parser.add_argument("--save-drafts", nargs="?", const="drafts.txt", default=None)
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    ref_date = date.fromisoformat(args.as_of)
    ensure_csv_files(args.contacts_csv, args.interactions_csv)

    if args.sensitivity:
        sens_df = run_sensitivity_comparison(args.contacts_csv, args.interactions_csv, ref_date)
        print(f"=== Policy Sensitivity Comparison (as of {ref_date.isoformat()}) ===")
        print("No contacts or interactions found." if sens_df.empty else sens_df.to_string(index=False))
        raise SystemExit(0)

    if args.check_in:
        notes_list = args.note if args.note else [""]
        batch_items = [
            {"date": ref_date, "channel": args.channel, "mutuality": args.mutuality, "notes": n}
            for n in notes_list
        ]
        updated = append_interactions_batch(
            contact_name=args.check_in,
            interactions=batch_items,
            contacts_path=args.contacts_csv,
            interactions_path=args.interactions_csv,
            dry_run=args.dry_run,
        )
        prefix = "[DRY RUN] Would log check-in(s) for" if args.dry_run else "Logged check-in(s) for"
        msg = f"{prefix} '{args.check_in}' on {ref_date.isoformat()} in {args.interactions_csv}." if updated else f"No contact named '{args.check_in}' found in {args.contacts_csv}."
        print(msg)

    queue = load_queue_from_csvs(args.contacts_csv, args.interactions_csv, ref_date)
    if args.contact:
        queue = queue[queue["name"].str.lower() == args.contact.strip().lower()].reset_index(drop=True)

    display_queue = queue[queue["is_due"]].reset_index(drop=True) if args.due_only else queue
    print(f"=== Outreach Queue (as of {ref_date.isoformat()}) ===")
    if display_queue.empty:
        print("No matching contacts.")
    else:
        print(
            display_queue[[
                "name",
                "relevance",
                "closeness",
                "days_since_contact",
                "consecutive_unanswered",
                "half_life_days",
                "decay_rate",
                "decay_fraction",
                "overdue_ratio",
                "is_due",
                "is_abandoned",
            ]]
        )

    if args.export_queue is not None:
        export_queue_csv(display_queue, args.export_queue)
        print(f"\nExported queue CSV to '{args.export_queue}'.")

    due_for_drafts = queue if args.contact else queue[queue["is_due"]].reset_index(drop=True)
    if args.limit is not None and args.limit >= 0:
        due_for_drafts = due_for_drafts.head(args.limit).reset_index(drop=True)

    print(f"\nTotal Contacts Due for Outreach: {len(due_for_drafts)}")

    generated_records: list[dict] = []
    if not due_for_drafts.empty:
        try:
            clients = make_clients()
        except Exception:
            clients = None

        drafts_cache = load_cache(DEFAULT_CACHE_PATH)
        print("\n" + "=" * 50 + "\n=== Generated Drafts for Due Contacts ===\n" + "=" * 50)

        for idx, row in due_for_drafts.iterrows():
            draft_text, was_cached, is_fallback = generate_draft(row, clients, drafts_cache, DEFAULT_CACHE_PATH)
            cache_tag = " (cached)" if was_cached else (" (fallback)" if is_fallback else "")
            print(
                f"\n--- [Contact {idx + 1}] {row['name']} "
                f"(Closeness: {row['closeness']}, Relevance: {row['relevance']}, "
                f"Half-Life: {row['half_life_days']:.4f}d, Overdue Ratio: {row['overdue_ratio']:.4f}x){cache_tag} ---\n{draft_text}"
            )
            generated_records.append({
                "index": idx + 1,
                "name": row["name"],
                "closeness": row["closeness"],
                "relevance": row["relevance"],
                "half_life_days": row["half_life_days"],
                "overdue_ratio": row["overdue_ratio"],
                "draft": draft_text,
            })
            if not was_cached and not is_fallback:
                time.sleep(0.5)

        if args.save_drafts:
            export_path = Path(args.save_drafts)
            export_drafts_to_file(generated_records, export_path, ref_date)
            print(f"\nSaved {len(generated_records)} draft(s) to '{export_path}' without duplicate API requests.")
