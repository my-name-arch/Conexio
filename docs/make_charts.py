"""Draws the paper/slide charts from the saved results (no API calls).

Usage: python docs/make_charts.py      -> docs/figures/*.png
"""
import json
from pathlib import Path
import random
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, PercentFormatter
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from evaluate import CONTACTS, regime  # noqa: E402
from Test import POLICY_REGIMES, compute_urgency  # noqa: E402

OUT = ROOT / "docs" / "figures"
OUT.mkdir(parents=True, exist_ok=True)

# Validated categorical slots (light mode) and text/grid inks
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e3e3e3"
plt.rcParams.update({
    "font.size": 12, "axes.edgecolor": GRID, "axes.labelcolor": TEXT_2, "xtick.color": TEXT_2, "ytick.color": TEXT_2,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.axisbelow": True, "savefig.dpi": 200, "savefig.bbox": "tight", "savefig.facecolor": "white",
})


def titles(fig, title, subtitle):
    fig.text(0.01, 1.085, title, ha="left", va="bottom", fontsize=16, fontweight="bold", color=TEXT)
    fig.text(0.01, 1.02, subtitle, ha="left", va="bottom", fontsize=11.5, color=TEXT_2)


def load_drafts(name):
    d = json.loads((ROOT / "benchmark" / name).read_text())
    return [r for r in d["drafts"]["records"] if r.get("ok")]


def bootstrap_ci(records, key, n=5000):
    """95% CI for a rate, resampling contacts (each contact's drafts are not independent)."""
    per = pd.DataFrame(records).groupby("name")[key].mean().astype(float)
    rng, names = random.Random(0), list(per.index)
    means = sorted(per.loc[[rng.choice(names) for _ in names]].mean() for _ in range(n))
    return per.mean(), means[int(0.025 * n)], means[int(0.975 * n)]


# ---------------------------------------------------------------------------
# 1. Who gets the outreach: decay model vs fixed reminders
# ---------------------------------------------------------------------------
def chart_cadence():
    labels = {1: "Just met", 2: "Acquaintance", 3: "Friendly", 4: "Close friend\nor mentor", 5: "Inner circle"}
    params = regime(POLICY_REGIMES["baseline"])
    rows = []
    for _, _, _, c, r, _ in CONTACTS:
        c = max(1, min(5, c))
        iv = next((d for d in range(1, 5000) if compute_urgency(d, c, r, **params)[4]), None)
        rows.append({"closeness": c, "per_year": 0 if iv is None else 365 // iv})
    df = pd.DataFrame(rows)
    by = df.groupby("closeness")["per_year"].agg(["mean", "size"])
    total = int(df["per_year"].sum())

    fig, ax = plt.subplots(figsize=(10, 5.4))
    x = range(len(by))
    bars = ax.bar(x, by["mean"], width=0.5, color=BLUE, label="Conexio (decay model, baseline pace)")
    for b, v in zip(bars, by["mean"]):
        ax.text(b.get_x() + b.get_width() / 2, v - 0.6, f"{v:.0f}", ha="center", va="top", fontsize=13, fontweight="bold", color="white")
    for days, color in ((14, ORANGE), (30, AQUA)):
        y = 365 // days
        ax.axhline(y, color=color, linewidth=2, label=f"Fixed reminder every {days} days ({y} per person)")
    ax.set_xticks(list(x), [f"{labels[c]}\n(n={n})" for c, n in zip(by.index, by["size"])])
    ax.set_ylabel("Messages per person per year")
    ax.set_ylim(0, max(by["mean"].max(), 26) * 1.25)
    ax.grid(axis="x", visible=False)
    ax.legend(frameon=False, loc="upper right", fontsize=10.5, labelcolor=TEXT)
    titles(fig, "Conexio contacts weaker ties more often and close friends less",
           f"Average messages per year for the 25 benchmark contacts, by closeness. Totals: Conexio {total}, "
           f"every 14 days {25 * (365 // 14)}, every 30 days {25 * (365 // 30)}.")
    fig.savefig(OUT / "1_cadence_by_closeness.png")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 2. Prompt experiment A/B/C
# ---------------------------------------------------------------------------
def chart_prompt_experiment():
    versions = [("A. Original\nprompt", "results_claude-haiku-5-5.json"),
                ("B. Stricter\nrules", "results_haiku_prompt_strict_rules.json"),
                ("C. Stricter rules,\nno gap-filling", "results_haiku_prompt_no_gap_filling.json")]
    data = [(label, load_drafts(f)) for label, f in versions]

    fig, axes = plt.subplots(1, 2, figsize=(11, 5.2), sharey=True)
    for ax, key, heading in ((axes[0], "invented", "Drafts containing invented details"),
                             (axes[1], "under_60", "Drafts under 60 words")):
        stats = [bootstrap_ci(recs, key) for _, recs in data]
        x = range(len(stats))
        means = [m for m, _, _ in stats]
        ax.bar(x, means, width=0.5, color=BLUE)
        if key == "invented":
            ax.errorbar(x, means, yerr=[[m - lo for m, lo, _ in stats], [hi - m for m, _, hi in stats]],
                        fmt="none", ecolor=TEXT_2, elinewidth=1.2, capsize=5)
        for i, (m, lo, hi) in enumerate(stats):
            top = hi if key == "invented" else m
            ax.text(i, top + 0.03, f"{m:.0%}", ha="center", va="bottom", fontsize=13, fontweight="bold", color=TEXT)
        ax.set_xticks(list(x), [label for label, _ in data], fontsize=10.5)
        ax.set_title(heading, loc="left", fontsize=12.5, color=TEXT, pad=10)
        ax.set_ylim(0, 1.12)
        ax.yaxis.set_major_formatter(PercentFormatter(1.0))
        ax.grid(axis="x", visible=False)
    titles(fig, "Removing the instructions that invited invention cut it from 72% to 21%",
           "Claude Haiku 5.5, 25 contacts × 5 drafts per prompt, each fact-checked by Claude Opus 5.5. "
           "Whiskers: 95% CI, resampling contacts.")
    fig.savefig(OUT / "2_prompt_experiment.png")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 2b. Poster version of the prompt experiment: one panel, large type, labeled axes
# ---------------------------------------------------------------------------
def chart_prompt_poster():
    versions = [("A. Original\nprompt", "results_claude-haiku-5-5.json"),
                ("B. Stricter\nrules", "results_haiku_prompt_strict_rules.json"),
                ("C. Stricter rules,\nno gap-filling", "results_haiku_prompt_no_gap_filling.json")]
    stats = [bootstrap_ci(load_drafts(f), "invented") for _, f in versions]
    means = [m for m, _, _ in stats]

    fig, ax = plt.subplots(figsize=(10, 7.5))
    x = range(len(stats))
    ax.bar(x, means, width=0.55, color=BLUE)
    ax.errorbar(x, means, yerr=[[m - lo for m, lo, _ in stats], [hi - m for m, _, hi in stats]],
                fmt="none", ecolor=TEXT_2, elinewidth=2, capsize=9)
    for i, (m, lo, hi) in enumerate(stats):
        ax.text(i, hi + 0.03, f"{m:.0%}", ha="center", va="bottom", fontsize=30, fontweight="bold", color=TEXT)
    ax.set_xticks(list(x), [label for label, _ in versions], fontsize=19, color=TEXT)
    ax.set_xlabel("Prompt version tested", fontsize=21, labelpad=14, color=TEXT)
    ax.set_ylabel("Drafts containing invented details", fontsize=21, labelpad=14, color=TEXT)
    ax.set_ylim(0, 1.0)
    ax.yaxis.set_major_formatter(PercentFormatter(1.0))
    ax.tick_params(axis="y", labelsize=18)
    ax.grid(axis="x", visible=False)
    ax.set_title("Invented details dropped from 72% to 21%", loc="left", fontsize=26, fontweight="bold",
                 color=TEXT, pad=34)
    ax.text(0, 1.025, "Claude Haiku 5.5 · 125 drafts per prompt · whiskers show 95% confidence intervals",
            transform=ax.transAxes, fontsize=15, color=TEXT_2, va="bottom")
    for ext in ("png", "svg"):
        fig.savefig(OUT / f"poster_prompt_experiment.{ext}", dpi=300)
    plt.close(fig)


# ---------------------------------------------------------------------------
# 3. Enron reply times
# ---------------------------------------------------------------------------
def chart_reply_times():
    r = json.loads((ROOT / "enron" / "calibration_results.json").read_text())["reply_latency"]
    pts = sorted((float(h), int(p)) for p, h in r["latency_hours_percentiles"].items())
    hours = [max(h, 0.05) for h, _ in pts]
    share = [p / 100 for _, p in pts]

    fig, ax = plt.subplots(figsize=(10, 5.2))
    ax.plot(hours, share, color=BLUE, linewidth=2.2, solid_capstyle="round")
    ax.fill_between(hours, share, color=BLUE, alpha=0.08, linewidth=0)
    ax.set_xscale("log")
    ticks = [0.1, 1, 24, 72, 168, 720]
    ax.set_xticks(ticks)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: {0.1: "6 min", 1: "1 hour", 24: "1 day", 72: "3 days",
                                                              168: "7 days", 720: "30 days"}.get(v, "")))
    ax.minorticks_off()
    ax.set_xlim(0.08, 720)
    ax.set_ylim(0, 1.05)
    ax.yaxis.set_major_formatter(PercentFormatter(1.0))
    ax.set_xlabel("Time from first message to reply (log scale)")
    ax.set_ylabel("Share of replies received")
    ax.grid(axis="x", visible=False)
    for h, key, label, xy_text, ha in ((24, "1_day", "within a day", (5, 0.93), "right"),
                                       (168, "7_days", "within 7 days\n→ Conexio's grace period", (168, 0.70), "center")):
        y = r["share_of_replies_within"][key]
        ax.plot([h], [y], marker="o", markersize=9, color=BLUE, markeredgecolor="white", markeredgewidth=2, zorder=3)
        ax.annotate(f"{y:.1%} {label}", (h, y), xytext=xy_text, ha=ha, va="center" if ha == "right" else "top",
                    fontsize=11, color=TEXT, arrowprops={"arrowstyle": "-", "color": TEXT_2, "linewidth": 1})
    ax.annotate(f"Median {r['latency_hours_median']} hours", (r["latency_hours_median"], 0.5), xytext=(0.12, 0.62),
                fontsize=11, color=TEXT, arrowprops={"arrowstyle": "-", "color": TEXT_2, "linewidth": 1})
    ax.plot([r["latency_hours_median"]], [0.5], marker="o", markersize=8, color=BLUE, markeredgecolor="white", markeredgewidth=2)
    titles(fig, "Most email replies arrive fast; after a week, a reply is unlikely",
           f"Enron corpus, headers only: {r['replied_within_30_days']:,} replies to thread-starting messages "
           "(\"RE:\" on the same subject within 30 days).")
    fig.savefig(OUT / "3_enron_reply_times.png")
    plt.close(fig)


# ---------------------------------------------------------------------------
# 4. Two models, same original prompt
# ---------------------------------------------------------------------------
def chart_models():
    haiku, gemini = load_drafts("results_claude-haiku-5-5.json"), load_drafts("results_gemini-3.5-flash.json")
    metrics = [("Exactly one question", "one_question"), ("Under 60 words", "under_60"),
               ("Invented details", "invented")]
    rate = lambda recs, k: sum(bool(r[k]) for r in recs) / len(recs)
    lat = lambda recs: pd.Series([r["latency_s"] for r in recs]).median()

    fig, ax = plt.subplots(figsize=(10, 4.6))
    y = range(len(metrics))
    h = 0.32
    for offset, recs, color, name in ((-h / 2 - 0.02, haiku, BLUE, f"Claude Haiku 5.5 ({len(haiku)} drafts)"),
                                      (h / 2 + 0.02, gemini, ORANGE, f"Gemini 3.5-flash ({len(gemini)} drafts)")):
        vals = [rate(recs, k) for _, k in metrics]
        ax.barh([i + offset for i in y], vals, height=h, color=color, label=name)
        for i, v in zip(y, vals):
            ax.text(v + 0.012, i + offset, f"{v:.0%}", va="center", fontsize=11.5, color=TEXT)
    ax.set_yticks(list(y), [m for m, _ in metrics])
    ax.invert_yaxis()
    ax.set_xlim(0, 1.12)
    ax.xaxis.set_major_formatter(PercentFormatter(1.0))
    ax.grid(axis="y", visible=False)
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=2, fontsize=10.5, labelcolor=TEXT)
    titles(fig, "Two models from different companies invented details at nearly the same rate",
           f"Same original prompt. Median response time: Haiku {lat(haiku):.1f} s, Gemini {lat(gemini):.1f} s. "
           "Both returned valid structured output 100% of the time.")
    fig.savefig(OUT / "4_model_comparison.png")
    plt.close(fig)


if __name__ == "__main__":
    chart_cadence()
    chart_prompt_experiment()
    chart_prompt_poster()
    chart_reply_times()
    chart_models()
    print("Wrote", ", ".join(sorted(p.name for p in OUT.glob("*.png"))))
