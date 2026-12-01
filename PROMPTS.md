# PROMPTS.md

This is where the AI (Claude Code) was wrong, and what I did about it. I write it as I go.
(English is not my first language, so Claude helped me with the wording. The decisions and the reasons are mine.)

Each entry has: date, what I asked, what the AI gave, what was wrong, what I did, and a commit link.

---

## 1. 2026-12-01: The AI used the wrong clock to check if a hold expired

- **What I asked:** Design how a hold and a confirm should work, so no event is ever oversold.
- **What the AI gave:** A design that locks the event row and then checks whether old holds have expired, using "now". It did not say which "now" to use.
- **What was wrong:** In Postgres, `now()` is the time the transaction *started*, not the current time. Suppose a request waits for the lock and the hold expires while it waits. The request still uses the old start time, so it treats the expired hold as active and can confirm it. At the same moment, another user may already have taken those seats. That is an oversell, and it breaks G1.
- **What I did:** I asked for a second review of the design, and the review found this. I added a rule to the design: always read the time with Python `timezone.now()` *after* getting the lock, and never use the database `now()`. Task 4 has a test for the exact moment of expiry.
- **Commit:** [e96c385](https://github.com/vyshnavigl123/seat-booking/commit/e96c385) (design doc)

## 2. 2026-12-01: The AI returned the wrong booking when an idempotency key was reused

- **What I asked:** Make confirm idempotent, so the same key always gives the same booking.
- **What the AI gave:** If two confirm requests clash on the same key, catch the database error, read the booking again, and return it with 200.
- **What was wrong:** The same key can be sent for two *different* holds. In that case the code would return the *other* hold's booking as if it was a success. The user would think their hold was confirmed, but it was not. Also, catching the error inside the transaction leaves the transaction broken in Postgres.
- **What I did:** I changed the design. If the key is already used for a different hold, return **409 Conflict** and never return the other booking. The save runs inside a savepoint (a nested `atomic()`), so the error does not break the main transaction. Task 4 has a test for this (`test_same_key_on_other_reservation_conflicts`).
- **Commit:** [e96c385](https://github.com/vyshnavigl123/seat-booking/commit/e96c385) (design doc)

## 3. 2026-12-01: The AI's "undo" silently failed and left a bug in the code

- **What I asked:** Prove that the `seats` check really rejects `true`. In Python, `isinstance(True, int)` is `True`, so a JSON `true` could be read as 1 seat.
- **What the AI gave:** It changed the check to `isinstance` on purpose and ran the tests. The test for `True` failed, which was good: it proves the test works. Then it tried to undo the change with `git checkout -- booking/services.py`.
- **What was wrong:** `services.py` was a new file and not committed yet, so `git checkout` had nothing to restore. The command failed quietly, and the deliberate bug (`isinstance`) stayed in the code. If nobody had looked, `{"seats": true}` would have been accepted as a 1-seat hold.
- **What I did:** We checked the file after the "undo" and saw the bug was still there. We fixed the line back to `type(value) is not int` and ran the full test suite again (22 passed). Lesson: after any temporary change, check the file itself; don't trust that the undo worked.
- **Commit:** [13250a8](https://github.com/vyshnavigl123/seat-booking/commit/13250a8)

## 4. 2026-12-01: The AI's load-test script broke twice before it tested anything

- **What I asked:** A script that signs up 50 users and makes them all try to hold a seat at the same moment, so I can test the deployed app for oversell.
- **What the AI gave:** `scripts/hammer.py`, using passwords like `Hammer-<username prefix>-pw!`, run against `python manage.py runserver`.
- **What was wrong:**
  1. Django's password rules rejected every signup with "The password is too similar to the username", so the script stopped before sending any holds.
  2. When it ran against `runserver`, requests got "Connection reset by peer". Django's dev server only queues 5 waiting connections, so it cannot take 50 at once. The script crashed instead of reporting the problem.
- **What I did:** Random passwords (`secrets.token_urlsafe`). Connection errors are now counted and reported instead of crashing the script. And I load-test against `gunicorn`, the same server that runs in production, not the dev server. Result: 50 users, 10 seats, exactly 10 holds, 40 refused with 409, and the counts reconcile.
- **Commit:** [ab4e588](https://github.com/vyshnavigl123/seat-booking/commit/ab4e588)

## 5. 2026-12-01: The AI made the "check, then act" race in signup that the whole project is about avoiding

- **What I asked:** A signup API and a signup page that refuse a username that is already taken.
- **What the AI gave:** Code that checks `User.objects.filter(username=...).exists()` first, and creates the user only if the name is free.
- **What was wrong:** It is the same kind of race as overselling the last seat. If two people sign up with the same name at the same instant, both checks pass. Then the database's unique rule stops the second insert, but the code didn't catch that error, so the user got a **500 error**. A second AI review fired 4 signups at the live app and got 201, 500, 500, 500. Also, a username containing a NUL character (`\u0000`) crashed with 500, because Postgres cannot store it.
- **What I did:** Let the database decide. The insert runs in `transaction.atomic()`, and `IntegrityError` becomes a clean 400 "that username is taken", on both the API and the page. NUL characters are rejected with 400. New tests: 8 threads sign up with the same name and get exactly one 201 and seven 400s, with no 500s.
- **Commit:** [220d0b6](https://github.com/vyshnavigl123/seat-booking/commit/220d0b6)
