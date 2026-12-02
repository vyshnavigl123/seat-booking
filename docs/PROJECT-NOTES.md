# Project Notes: start here

Everything needed to pick this project back up, in one place.

## Live

- **App:** https://seat-booking-xzqi.onrender.com (Render free plan, Singapore). Database: Neon, Singapore.
- **Live load test (1 Dec):** 50 users, 10 seats, exactly 10 holds and 40 refused (409). Confirm twice gives 201 then 200. A stranger's cancel gives 404.

- **Full requirement check (2 Dec):** `python scripts/acceptance.py --base-url https://seat-booking-xzqi.onrender.com --wait-expiry` gave 48/48 PASS, including a real 2-minute expiry. Local suite: 122 tests.

## The challenge

- **What:** Snovasys Fresher Hiring Challenge 2026, Round 2. A seat booking backend.
- **Deadline:** **Sat 5 Dec 2026, 00:00 IST** (the end of Friday 4 Dec). The form locks then, with no extension.
- **Links:**
  - Problem: https://hackathon.snovasys.com/event/4
  - Rules and marking: https://hackathon.snovasys.com/event/4/instruction
  - Submission form: https://hackathon.snovasys.com/project/1454/submit
- **Rules that matter:**
  - AI is allowed and expected. Another *person* doing the work is not.
  - Vyshnavi drives: she reads every change, runs the tests and commits.
  - Commit as you go, because they read the history.
  - Keep the repo **private until the deadline**, then make it public.
  - Shortlisted candidates explain the code and change it live.
- **Pass mark:** 70/100. Hard gates G1 to G4: fail any one and the submission fails.

## The docs

| File | What it is |
|---|---|
| `docs/superpowers/specs/2026-12-01-seat-booking-design.md` | The approved design: what we build and why |
| `docs/superpowers/plans/2026-12-01-seat-booking.md` | The 9-task build plan with every test and command |
| `PROMPTS.md` | Her log of where the AI was wrong (graded) |
| `docs/PROJECT-NOTES.md` | This file |

## Decisions made (2026-12-01)

- **Stack:** Python and Django, plus Django REST Framework. Postgres (Neon) for the database, Render for hosting.
- **No-oversell method:** lock the event row (`select_for_update`), then count. We chose this over a seats counter because the seat numbers can't drift (G5) and expiry is just a time check (G2).
- **Clock:** use the Python `timezone.now()`, read *after* the lock. Never the database `now()`.
- **Limits:**
  - Max 10 seats per hold, and max 10 active seats per user per event.
  - Hold timer is 120 seconds.
  - Events can't be edited or deleted.
  - Someone else's booking returns 404.
- **Work style:** Claude builds one task at a time. Vyshnavi reviews and commits after each.

## PROMPTS.md entries waiting to be written

1. **2026-12-01:** The AI's first design used the database `now()`, which is the transaction start time. That would have reopened the oversell race. A review caught it, and we switched to the Python clock read after the lock.
2. **2026-12-01:** The AI's first design returned the *other* reservation when an idempotency key was reused, where it should have returned 409. It was fixed in the design.
3. ~~Task 3 type check~~ written as entry 3 (the silent undo bug).
4. Task 4: why confirm also locks the event row (the expiry race).
5. ~~Task 5~~ This is not an AI mistake, so it goes in the README as G1 evidence, not in PROMPTS.md. Without `select_for_update`, 50 users on 10 seats got **14** holds, and 2 buyers both got the last seat. With the lock: exactly 10, and 1.

PROMPTS.md needs at least 5 entries, and only *real* AI mistakes count. We have 3. Add new ones as they happen. Never invent them.

## Progress

Tick these as tasks are committed.

- [x] Task 1: Project setup, Postgres, private GitHub repo
- [x] Task 2: Models and DB constraints
- [x] Task 3: Hold service (G1, G5)
- [x] Task 4: Confirm and cancel (G3, G4)
- [x] Task 5: Concurrency tests
- [x] Task 6: API
- [x] Task 7: Pages and expiry cleanup
- [x] Task 8: Deploy to Render and Neon, plus the live load test (target **Wed 2 Dec**)
- [~] Task 9 (README done; form + make public left): README, PROMPTS.md check, submission form

## How to resume in a new session

Tell Claude: "Read `docs/PROJECT-NOTES.md`, then continue from the first unticked task in the plan."

The detailed task ledger is in `.superpowers/sdd/2026-12-01-seat-booking/progress.md`. It is local only and not committed.
