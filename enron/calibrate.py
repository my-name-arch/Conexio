"""Calibrate Conexio's timing against Enron email headers (sender, recipients, time, subject only).

Usage: python -I calibrate.py <headers.csv> <out.json>

Measures
1. Contact gaps: for pairs of people who email each other in both directions, the typical number of days
   between "contact days". Compared against Conexio's hand-set half-lives.
2. Reply latency: after A emails B, how long until B emails A back with a "RE:" on the same subject.
   Sets a data-backed window after which a message can be treated as unanswered.
"""
import json
import math
import re
import sys

import pandas as pd

src, out = sys.argv[1], sys.argv[2]
MAX_RECIPIENTS = 3      # one-to-one or small group; excludes announcements and mailing lists
MIN_CONTACT_DAYS = 5    # a pair must have talked on at least this many days to count as a relationship
REPLY_WINDOW_DAYS = 30

df = pd.read_csv(src, dtype={"subject": str}).fillna({"subject": ""})
n_raw = len(df)
df = df.drop_duplicates(subset=["sender", "ts", "recipients", "subject"])  # folder copies carry different Message-IDs
n_unique = len(df)
small = df[df["n_recipients"] <= MAX_RECIPIENTS].copy()

# Directed edges: one row per (sender, recipient) message
small["recipient"] = small["recipients"].str.split(";")
edges = small.explode("recipient")
edges = edges[edges["sender"] != edges["recipient"]][["ts", "sender", "recipient", "subject"]]
edges["day"] = edges["ts"] // 86400

# ---- 1. Contact gaps for reciprocal pairs ----
edges["a"] = edges[["sender", "recipient"]].min(axis=1)
edges["b"] = edges[["sender", "recipient"]].max(axis=1)
edges["a_to_b"] = edges["sender"] == edges["a"]
directions = edges.groupby(["a", "b"])["a_to_b"].nunique()
reciprocal = directions[directions == 2].index
pair_days = (edges.set_index(["a", "b"]).loc[reciprocal].reset_index()
             .groupby(["a", "b"])["day"].apply(lambda d: sorted(set(d))))
pair_days = pair_days[pair_days.apply(len) >= MIN_CONTACT_DAYS]

rows = []
for (a, b), days in pair_days.items():
    gaps = [y - x for x, y in zip(days, days[1:])]
    rows.append({"contact_days": len(days), "median_gap": float(pd.Series(gaps).median()), "gaps": gaps})
pairs = pd.DataFrame(rows)
all_gaps = pd.Series([g for gs in pairs["gaps"] for g in gs])
pairs["tier"] = pd.qcut(pairs["contact_days"], 3, labels=["least frequent third", "middle third", "most frequent third"])

def q(s, p):
    return round(float(s.quantile(p)), 1)

gap_summary = {
    "reciprocal_pairs": int(len(pairs)),
    "gaps_measured": int(len(all_gaps)),
    "median_of_pair_median_gaps_days": q(pairs["median_gap"], 0.5),
    "pair_median_gap_p25_p75_days": [q(pairs["median_gap"], 0.25), q(pairs["median_gap"], 0.75)],
    "all_gaps_median_days": q(all_gaps, 0.5),
    "all_gaps_p75_p90_days": [q(all_gaps, 0.75), q(all_gaps, 0.9)],
    "share_of_gaps_longer_than": {f"{d}_days": round(float((all_gaps > d).mean()), 3) for d in (7, 17, 32, 58, 90)},
    "by_frequency_tier": {
        str(t): {"pairs": int(len(g)), "median_gap_days": q(g["median_gap"], 0.5),
                 "contact_days_range": [int(g["contact_days"].min()), int(g["contact_days"].max())]}
        for t, g in pairs.groupby("tier", observed=True)
    },
}

# ---- 2. Reply latency ----
norm = lambda s: re.sub(r"^((re|fw|fwd)\s*:\s*)+", "", s.strip().lower())
edges["topic"] = edges["subject"].map(norm)
edges["is_re"] = edges["subject"].str.strip().str.lower().str.startswith("re")
by_pair_dir = {k: g.sort_values("ts") for k, g in edges.groupby(["sender", "recipient"])}
latencies, asked, answered = [], 0, 0
for (s, r), sent in by_pair_dir.items():
    back = by_pair_dir.get((r, s))
    sent = sent[(~sent["is_re"]) & (sent["topic"] != "")]  # messages that start a thread
    if back is None or sent.empty:
        asked += len(sent)
        continue
    back = back[back["is_re"]]
    for ts, topic in zip(sent["ts"], sent["topic"]):
        asked += 1
        match = back[(back["topic"] == topic) & (back["ts"] > ts) & (back["ts"] <= ts + REPLY_WINDOW_DAYS * 86400)]
        if not match.empty:
            answered += 1
            latencies.append((match["ts"].iloc[0] - ts) / 3600)
lat = pd.Series(latencies)
reply_summary = {
    "thread_starting_messages": asked,
    "replied_within_30_days": answered,
    "reply_rate": round(answered / max(asked, 1), 3),
    "latency_hours_median": q(lat, 0.5),
    "latency_hours_p75_p90_p95": [q(lat, 0.75), q(lat, 0.9), q(lat, 0.95)],
    "latency_hours_percentiles": {str(p): q(lat, p / 100) for p in range(1, 100)},  # for the cumulative chart
    "share_of_replies_within": {k: round(float((lat <= h).mean()), 3) for k, h in
                                {"1_hour": 1, "1_day": 24, "3_days": 72, "7_days": 168, "14_days": 336}.items()},
}

result = {
    "method": {
        "fields_used": "sender, recipients, timestamp, subject line (no message bodies)",
        "emails_in_headers_file": n_raw, "after_removing_folder_duplicates": n_unique,
        "max_recipients": MAX_RECIPIENTS, "min_contact_days_per_pair": MIN_CONTACT_DAYS,
        "reply_definition": f"B sends A a 'RE:' message with the same subject within {REPLY_WINDOW_DAYS} days of A's thread-starting message",
    },
    "contact_gaps": gap_summary,
    "reply_latency": reply_summary,
}
json.dump(result, open(out, "w"), indent=2)
print(json.dumps(result, indent=2))
