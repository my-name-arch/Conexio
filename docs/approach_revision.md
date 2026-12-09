# Approach (revised)

*Replaces the Approach section in the Phase 4 draft. Changes from the original are listed at the bottom.*

Our system uses a three-stage pipeline (contact storage, a half-life decay engine, and context-aware draft generation) to turn passive contact records into timely, low-friction follow-ups. The data layer stores contact profiles and a chronological interaction log in two linked tables. Each contact has a closeness rating and a relevance rating, each from 1 to 5, and each logged interaction records its date, channel, notes, and whether the exchange was mutual or one-sided (an outreach that has not been answered).

Outreach timing follows an exponential decay model inspired by Half-Life Regression (Settles & Meeder, 2016), rather than fixed calendar reminders. Each relationship has a half-life that grows with closeness and shrinks with relevance, so close ties can go longer without contact while important connections are revisited sooner. When the user's last message has gone unanswered for more than seven days, the relationship decays faster so that a gentle follow-up is suggested sooner; after two unanswered messages in a row, the contact is paused and no further nudges are made, which prevents intrusive repeated outreach. A contact enters the follow-up queue once the time since the last interaction reaches its half-life, and the queue is ordered by whether contacts are due, then by relevance, then by how overdue they are. Unlike Half-Life Regression, our parameters are not learned from data. We set them by hand, guided by the relationship-decay literature (Roberts & Dunbar, 2015), and checked them against real email behaviour in the Enron corpus (Klimt & Yang, 2004), using message headers only. Two rules come directly from that analysis: a message counts as unanswered only after seven days, because 94.5% of Enron replies arrived within a week, and no contact is nudged more often than every 14 days, because Enron coworkers were in contact about every 8 days and a professional network should be contacted less often than daily colleagues.

When the user selects a queued contact, a retrieval step (Lewis et al., 2020) gathers that contact's profile and full interaction history and assembles them into a prompt for Claude Haiku 5.5, with Google Gemini as a fallback. The model returns a structured draft (a subject line, the email body, and a short description of its tone) that is validated against a fixed schema. The prompt calibrates tone to relationship closeness, asks for a body under 60 words with one specific, easy-to-answer closing question, and restricts the model to details in the history: it may thank the contact for a suggestion or ask about it, but never claim the sender acted on it. The interface explains in plain language why each nudge occurred and what context was used, and requires the user to review, edit and approve every message before sending it themselves; Conexio never sends a message on its own.

---

## What changed from the Phase 4 draft

| Phase 4 draft said | Revised to | Why |
|---|---|---|
| "using corporate communication benchmarks from the Enron to establish realistic reply latencies and conversation depths" | Enron was used to check the hand-set timing and to set the 7-day reply window and 14-day minimum | That is what the Enron analysis actually did; "conversation depths" were not measured |
| Profiles track "domain overlap" and the feature extractor computes "rolling response times, thread continuity, and reciprocity ratios" | Closeness, relevance, and mutual/one-sided interactions | Those features were never built |
| "Half-Life Regression formulation" | A decay model *inspired by* Half-Life Regression, with hand-set parameters | Half-Life Regression learns its parameters from data; ours are not learned |
| "Reciprocal exchanges expand the half-life" | An unanswered message (after 7 days) shortens the half-life; two in a row pause the contact | Describes what the code does |
| "Once a contact's retention drops below an empirical threshold" | Due once time since the last interaction reaches the half-life | The threshold is the half-life itself |
| "assemble an instruction-tuned prompt for Google Gemini" | Claude Haiku 5.5, with Gemini as a fallback | The system switched to Haiku for speed and reliability |
| "drafts constrained to 20–40 words" | The prompt asks for under 60 words | Matches the code; with the revised prompt, 98% of drafts are under 60 words (average 45) |
| "closing with an open-ended, low-friction prompt" | One specific, easy-to-answer closing question | Matches the prompt; "open-ended" contradicts "easy to answer" |
