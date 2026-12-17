# Conexio

**A system for maintaining professional connections through relationship decay modeling and AI-assisted outreach.**

Weak ties such as alumni, mentors, and recruiters are some of the most valuable connections for finding new opportunities, and they are also the first to fade, because it is easy to lose track of *when* to reach out and *what* to say. Conexio tells you when to reconnect with each contact and drafts a short check-in email for you to edit and send yourself.

Dooley Kim and Laurice Jimu · COMP 484: Introduction to Artificial Intelligence · Macalester College · Fall 2026

![Conexio inbox card](docs/figures/poster_app_screenshot.png)

## How it works

![System architecture](docs/architecture.png)

- **Fixed code decides who and when.** Each relationship has a half-life based on how close you are and how much the person matters to you. More important contacts are checked on sooner; close friends get more room.
- **The AI writes the words.** Claude Haiku 5.5 (with Gemini as a fallback) drafts a short email using only your notes about that person.
- **You have the final say.** You edit and send every message. Conexio never sends anything on its own.

Two timing rules come from an analysis of the Enron email corpus (headers only): a message counts as unanswered only after **7 days**, because 94.5% of replies arrive within a week, and Conexio never suggests contacting the same person more often than **every 14 days**. After two unanswered messages in a row, it stops nudging you about that person.

## Key results

Tested on 25 synthetic contacts (full details in [RESULTS.md](RESULTS.md)):

- The timing model passed all 11 behavioral checks and suggested **494 messages a year versus 650** for a fixed 14-day reminder, directed toward weaker, more important ties.
- An automated fact-checker found that **72%** of drafts from the original prompt contained details not supported by the user's notes (69% with Gemini), which pointed to the prompt rather than the model.
- A revised prompt that limits the model to selecting and rephrasing the user's notes cut this to **21%**. About one draft in five still contains an unsupported detail, so every draft should be reviewed before sending.

![Prompt experiment](docs/figures/poster_prompt_experiment.png)

## Getting started

Requires Python 3.11 or later.

```bash
git clone https://github.com/my-name-arch/Conexio.git
cd Conexio
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Create a file named `.env` in the project folder with at least one API key:

```
ANTHROPIC_API_KEY=your-claude-key      # used first (Claude Haiku 5.5)
GEMINI_API_KEY=your-gemini-key         # optional fallback
```

Without a key, the app still runs and shows a simple template instead of an AI draft. `.env` is listed in `.gitignore`, so your keys are never committed.

## Running the app

```bash
streamlit run conexio_app.py
```

It opens in your browser at http://localhost:8501. (Running it with `python conexio_app.py` or the editor's Run button does not work; Streamlit apps must be started with `streamlit run`.)

- **Inbox:** one card per person who is due, with a plain-language reason ("why now"), a **Draft message** button, **Open in email**, **Copy text**, **I sent it**, and **They replied**.
- **People:** add or edit contacts using plain labels ("Just met" to "Inner circle", "Just social" to "Career-critical"), and log conversations.
- **How Conexio decides:** the check-in rhythm for every combination of closeness and importance, and how a connection fades over time.
- **Sidebar:** adjust your outreach style in words (Relaxed, Balanced, Actively networking) and switch between the default colours and the poster colour scheme.

The first run creates 11 sample contacts. Your own contacts are saved to `contacts.csv` and `interactions.csv`, which are ignored by git so they stay private.

## Command line

`Test.py` holds the core logic and also runs from the terminal:

```bash
python Test.py --due-only                      # show who is due and draft messages for them
python Test.py --contact "Priya Nair"          # draft for one person
python Test.py --sensitivity                   # compare the three pace settings
python Test.py --due-only --limit 3 --save-drafts drafts.txt
```

## Reproducing the evaluation

```bash
python evaluate.py --no-llm                                    # timing checks only, no API key needed
python evaluate.py --repeats 5 --judge                         # drafts with the current prompt, fact-checked
python evaluate.py --prompt original --repeats 5 --judge       # drafts with the original prompt
python docs/make_charts.py                                     # redraw the figures from saved results
```

The Enron calibration scripts are in [`enron/`](enron/); see [RESULTS.md](RESULTS.md) for the commands.

## Repository layout

| Path | Contents |
|---|---|
| `conexio_app.py` | The Streamlit app |
| `Test.py` | Core logic: decay model, prompt, drafting, data handling, command line |
| `evaluate.py` | Benchmark: 25 synthetic contacts, timing checks, draft scoring, fact-checker, prompt experiment |
| `enron/` | Header-only Enron analysis and aggregate results |
| `benchmark/` | Synthetic test contacts and saved results |
| `docs/` | Architecture diagram, figures, and paper drafts |
| `RESULTS.md` | Full results and limitations |

## Limitations

The decay weights are set by hand, the evaluation uses synthetic contacts rather than real users, and about one AI draft in five still contains a detail the user's notes do not support. Conexio is a research prototype: always read a draft carefully before sending it.
