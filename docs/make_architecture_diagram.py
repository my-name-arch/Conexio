"""Draws docs/architecture.png and .svg.  Usage: python docs/make_architecture_diagram.py docs/architecture"""
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

out = sys.argv[1]
fig, ax = plt.subplots(figsize=(10.6, 13))
ax.set_xlim(0, 106); ax.set_ylim(0, 130); ax.axis("off")

ZONES = {  # fill, edge
    "data":  ("#EEF2F7", "#5B6B82"),
    "det":   ("#E8F1FB", "#2F6DB5"),
    "gen":   ("#FBF0E6", "#C0661B"),
    "human": ("#EAF6EE", "#2E8B57"),
}

def box(x, y, w, h, title, body, zone, title_size=11.5):
    fill, edge = ZONES[zone]
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.4,rounding_size=1.6",
                                fc=fill, ec=edge, lw=1.6))
    ax.text(x + w / 2, y + h - 2.6, title, ha="center", va="top", fontsize=title_size, fontweight="bold", color="#1E2733")
    if body:
        ax.text(x + w / 2, y + h - 6.6, body, ha="center", va="top", fontsize=9.2, color="#2C3540", linespacing=1.45)

def arrow(x1, y1, x2, y2, label=None, color="#3A4554", ls="-", rad=0.0, lx=None, ly=None, ha="left"):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=16, lw=1.5,
                                 color=color, linestyle=ls, connectionstyle=f"arc3,rad={rad}"))
    if label:
        ax.text(lx if lx is not None else (x1 + x2) / 2 + 1.2, ly if ly is not None else (y1 + y2) / 2, label,
                fontsize=8.8, color=color, ha=ha, va="center", style="italic")

ax.text(50, 129.5, "Conexio System Architecture", ha="center", va="top", fontsize=15, fontweight="bold", color="#1E2733")

# 1. Data layer
box(8, 104, 38, 13, "contacts.csv", "name · how we met\ncloseness (1–5) · relevance (1–5)", "data")
box(54, 104, 38, 13, "interactions.csv", "date · channel · notes\nmutual or one-sided", "data")

# 2. Decay engine
box(14, 80, 72, 17, "Decay Engine", 
    "decay rate  λ = λ₀ · exp(−β(c−1) + γ(r−1) + b)      half-life  t½ = ln 2 / λ\n"
    "b = 0.25 once a message has gone 7+ days without a reply\n"
    "due once days since last contact ≥ t½ (minimum 14)  ·  paused after 2 unanswered", "det")
arrow(27, 104, 38, 97.6); arrow(73, 104, 62, 97.6)

# 3. Queue
box(26, 64, 48, 10, "Ranked Follow-Up Queue", "due first → higher relevance → more overdue", "det")
arrow(50, 80, 50, 74.6)

# 4. Prompt builder
box(14, 43.5, 50, 14.5, "Prompt Builder (retrieval step)",
    "how we met · closeness · relevance\nfull interaction history, each marked\nmutual or one-sided", "det")
arrow(45, 64, 41, 58.6, "user selects a contact", lx=46, ly=61.2)

# 5. Cache
box(70, 43.5, 22, 14.5, "Draft Cache", "key = name +\nSHA-256 of prompt", "det", title_size=10.5)
arrow(64.6, 51.2, 69.4, 51.2)

# 6. AI model
box(14, 22, 50, 15.5, "Claude Haiku 5.5 (Gemini as fallback)",
    "structured JSON validated by Pydantic\nOutreachDraft: subject · body · tone_rationale\nretries → fallback model → template", "gen")
arrow(39, 43.5, 39, 38.1, "cache miss", lx=40.5, ly=40.8)

# 7. Human review
box(14, 2, 72, 13.5, "Human Review (Streamlit)",
    "read the rationale and history · edit the draft · approve\n“Approve & Log Check-In” records the message as a new interaction", "human")
arrow(39, 22, 39, 16.1)
arrow(81, 43.5, 74, 16.1, "cache hit", color="#3A4554", rad=0.0, lx=79.5, ly=31, ha="left")

# Feedback loop: approve -> interactions.csv
arrow(86.6, 8.5, 92.6, 110.5, color="#2E8B57", rad=0.18, label="logged check-in\nresets the clock", lx=79, ly=69, ha="left")

# Legend: who decides what
for i, (zone, text) in enumerate([("det", "Fixed code decides who and when"),
                                   ("gen", "The AI model writes the words"),
                                   ("human", "The person has the final say")]):
    fill, edge = ZONES[zone]
    x = 3 + i * 35
    ax.add_patch(FancyBboxPatch((x, 121.6), 2.4, 2.4, boxstyle="round,pad=0.2", fc=fill, ec=edge, lw=1.4))
    ax.text(x + 3.6, 122.8, text, fontsize=9.2, va="center", color="#2C3540")
fig.savefig(out + ".png", dpi=200, bbox_inches="tight", facecolor="white")
fig.savefig(out + ".svg", bbox_inches="tight", facecolor="white")
