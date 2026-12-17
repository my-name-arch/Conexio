# 3. System Architecture

*Draft for editing. Bracketed notes are for us and should be removed before submission.*

## 3.1 Overview

Conexio is a three-stage pipeline with a person at the end of it (Figure 1). Contact records and interaction logs are stored in two CSV files. A decay engine reads them and decides which contacts are due for a follow-up. For a contact the user selects, a prompt builder assembles that person's history, and Claude Haiku 5.5 drafts a short check-in email (with Google Gemini as a fallback). The user then reviews, edits and approves the draft in a Streamlit interface, and the approved check-in is written back to the interaction log. Writing it back resets that contact's decay clock, which closes the loop.

The system is written in Python. The core logic lives in a single module (`Test.py`), the interface in `conexio_app.py`, and the evaluation harness in `evaluate.py`.

![Figure 1: Conexio system architecture](architecture.png)

*Figure 1. Conexio's pipeline. Blue stages are deterministic code that decides who to contact and when; the orange stage is the language model, which only writes the message; the green stage is the person, who reviews and approves every draft. An approved check-in is logged as a new interaction, which resets that contact's decay.*

## 3.2 Data layer

Conexio stores data in two related tables. `contacts.csv` holds one row per person: a name, how the user met them, a closeness rating from 1 to 5, and a relevance rating from 1 to 5. `interactions.csv` holds one row per touchpoint: the contact it belongs to, a date, a channel (email, LinkedIn, in person and so on), free-text notes, and whether the exchange was **mutual** or **one-sided**. A one-sided interaction is an outreach that has not yet been answered.

Keeping interactions separate from contacts means each contact accumulates a history rather than a single "last contacted" date. That history drives both the decay engine, which looks at the most recent interaction and the run of unanswered ones, and the prompt builder, which gives the model the full record. When an interaction has no mutuality label, the system assumes in-person meetings were mutual and other channels were one-sided. If either file is missing, the system creates it with starter data so the app always opens.

## 3.3 Decay engine

The decay engine turns each contact's record into a follow-up decision. Each contact has a decay rate λ that depends on closeness *c*, relevance *r*, and whether the last message went unanswered:

λ = λ₀ · exp(−β(c − 1) + γ(r − 1) + b)

where λ₀ = 0.04 is the base rate, β = 0.30 slows decay for closer ties, γ = 0.20 speeds it up for more relevant ties, and *b* = 0.25 is added when the user's most recent message has gone unanswered for more than seven days. The rate is never allowed to fall below 0.001. The half-life is t½ = ln 2 / λ, with a minimum of 14 days, and a contact becomes **due** once the days since the last interaction reach its half-life. Section 2 derives this formulation in detail. [Check that Section 2 uses this updated formula with relevance and the one-sided term.]

Several rules override the formula. A contact with relevance 1 and closeness 2 or lower is never nudged, since it is not worth maintaining. A contact with two unanswered messages in a row is marked **abandoned** (shown to the user as "paused") and is not nudged again, which keeps the tool from repeatedly messaging someone who has not replied. Closeness and relevance values outside 1–5 are clamped into range.

Two further rules come from our analysis of the Enron email corpus (Section 4). A message counts as unanswered only after a **seven-day grace period**, because 94.5% of Enron replies arrived within a week; until then the contact is shown as awaiting a reply, and neither the faster decay nor the abandonment count applies. And no contact is nudged more often than **every 14 days**, because Enron coworkers were in contact about every 8 days, and a student's professional network should be contacted less often than daily colleagues.

The engine supports three policy regimes, which the user selects in the interface:

| Regime | λ₀ | β | Intended use |
|---|---|---|---|
| Baseline | 0.04 | 0.30 | Default |
| Aggressive networking | 0.08 | 0.30 | Job search, frequent outreach |
| Relaxed personal | 0.02 | 0.50 | Friends and low-pressure ties |

## 3.4 Ranked follow-up queue

The engine's output is a ranked queue. Due contacts come first, then contacts with higher relevance, then contacts that are further past their half-life. For each contact, the queue also records the values behind the decision: days since last contact, half-life, how overdue the contact is, the run of unanswered messages, and whether the contact is due or abandoned. The interface shows these values so the user can see *why* a contact was surfaced.

## 3.5 The deterministic–generative boundary

The central design decision is where the language model is allowed to act. **Deterministic code decides who to contact and when. The language model only decides what words to suggest. The person decides whether anything is sent.**

We drew the boundary here for three reasons. First, timing decisions should be explainable and reproducible: the same records always produce the same queue, and every decision can be traced to a formula and its inputs. Second, it limits the damage a model error can do. A model that invents a detail produces a bad draft, which the user can fix or discard, but it cannot cause the tool to message the wrong person or message someone too often. Third, it keeps the user in control of their own relationships, which responds to the trust and authenticity concerns raised by Hancock et al. (2020), Hohenstein et al. (2023) and Mieczkowski et al. (2021). Conexio never sends a message itself; the user copies the approved draft and sends it.

## 3.6 Prompt construction (retrieval)

When the user selects a contact, the prompt builder retrieves that contact's record and full interaction history and assembles them into a prompt: the recipient's name, how they met, closeness, relevance, whether the most recent interaction was mutual or one-sided, and every interaction from oldest to newest, each with its date, channel, mutuality and notes. This is a simple form of retrieval-augmented generation (Lewis et al., 2020): the model receives the facts about this particular relationship instead of writing a generic check-in.

A fixed system instruction tells the model how to write. Tone depends on closeness: respectful and concise for closeness 1–2 (mentors, recruiters, weak ties), warm and casual for closeness 3–5 (peers and friends). The draft must refer to one specific thing from the history in its own words without adding new context, mention only the one or two notes most worth following up on, give a reason for reaching out that comes only from the history, stay under 60 words, end with exactly one specific and easy-to-answer question, never mention how much time has passed, avoid generic filler, and not assume a reply when the last message was one-sided. It must not invent facts, and in particular must never claim the sender did, read, applied to or decided anything the history does not record: a suggestion in the notes can be thanked for or asked about, but not claimed as done. These rules come from the prompt experiment in Section 4, which found that an earlier instruction to connect the notes to "a concrete thought or current context" was the main source of invented details. In the interface, the user can also add optional guidance for a single draft, such as a topic to ask about, which is appended to the history.

## 3.7 Structured output and validation

The model does not return free text. Each request asks the model for JSON that matches a Pydantic schema, `OutreachDraft`, with three fields: a subject line, the email body, and a short description of the tone used. The response is validated against the schema before it is used, so a malformed or incomplete response is rejected rather than shown to the user. Claude Haiku 5.5 does not accept a custom sampling temperature, so drafts vary naturally between requests; it thinks briefly before answering, and we set its effort level to low because the emails are short. (Gemini requests use a temperature of 0.7.) In our benchmark, all of the drafts we received matched the schema (Section 4).

## 3.8 Failure handling

Calls to a hosted model fail in ordinary ways: rate limits, overloaded servers and network errors. Conexio handles these in three layers. Failed requests are retried with increasing waits (by the Anthropic SDK for Claude, and up to three attempts for Gemini). If a model keeps failing, the system tries the next model in the fallback list: Claude Haiku 5.5, then Gemini 3.5-flash. If every model fails, it returns a simple template draft built from how the user met the contact, and the interface marks it clearly as a fallback. The interface therefore always shows something the user can work with, and never presents a fallback as a real draft.

## 3.9 Draft cache

Generated drafts are saved in a local cache file. The cache key combines the contact's name with a SHA-256 fingerprint of the system instruction and the full prompt. If nothing about the request has changed, the saved draft is shown immediately with no API call. If anything changes, such as a new interaction, an edited system instruction or new user guidance, the fingerprint changes and a fresh draft is generated. The user can also force a new draft, which removes the saved one. Each draft costs a fraction of a cent with Claude Haiku, but the cache still makes repeat views instant and keeps the Gemini fallback within its free tier of 20 requests per model per day.

## 3.10 Human review interface

The Streamlit interface is where the user reviews and decides. A sidebar sets the as-of date and policy regime, filters the queue to due contacts or hides abandoned ones, and can display a side-by-side comparison of all three regimes. The main view shows the ranked queue. Selecting a contact shows the rationale for the nudge (how they met, closeness, relevance, last contact date, status, and the number of unanswered messages) along with the interaction history.

The draft appears in an editable text box. When the user is satisfied, they record the check-in with a date, channel and mutuality using **Approve & Log Check-In**. This appends a new row to `interactions.csv`, which resets the contact's decay and, if the message goes unanswered, counts toward the abandonment rule.

## 3.11 Evaluation harness

A separate script, `evaluate.py`, tests the system without touching the user's real data. It generates 25 synthetic contacts with edge cases, checks the decay engine against eight expected behaviors, simulates a year of follow-ups under each policy and under fixed 14- and 30-day reminders, and generates drafts that it scores automatically for format, length, question count, mentions of elapsed time, and formality. Rate-limit errors are retried, and when a model's daily quota runs out the remaining calls are skipped and the limit is recorded. Section 4 reports the results.
