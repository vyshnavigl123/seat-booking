# Seat Booking Backend: Design

Date: 2026-12-01
Author: Vyshnavi G (with Claude Code)

## Intent

This is the Round 2 submission for the Snovasys Fresher Hiring Challenge 2026. It is a booking backend for limited-capacity events. Its job is to hand out exactly the seats that exist, fairly, under concurrent load.

**Deadline:** Saturday 5 Dec 2026, 00:00 IST (the end of Friday 4 Dec). The form locks then.

The marking rewards correctness under concurrency (35), integrity and edge cases (15), working flows (15), an honest PROMPTS.md (15), engineering (10) and docs (10). Pass mark is 70.

There are hard gates. Failing any one of G1 to G4 fails the submission:

- **G1 No oversell.** `active_holds + confirmed <= capacity` at every moment, enforced by the database.
- **G2 Holds release themselves** when their TTL lapses.
- **G3 Confirm is idempotent.** The same idempotency key yields exactly one booking.
- **G4 Owners only.** This is checked server-side.
- **G5 Books reconcile.** `available = capacity - active_holds - confirmed`, exactly.

## Goals

- All five guarantees hold under concurrent requests against the deployed app.
- A small, readable Django codebase that Vyshnavi can explain and change live.
- Commits made as work progresses (judges read the history).
- PROMPTS.md written as she goes.
- A public URL, a real Postgres database, and a README with exact run and deploy steps that a stranger can follow.
- Own tests, including a real concurrency test.

## Non-goals

- Seat maps or assigned seat numbers. Seats are a count.
- Payments, email and password reset.
- Fancy UI. Plain Django templates are enough, with one small JS countdown.
- Organiser approval flows or roles beyond "the creator of an event is its organiser".

## Anti-goals (failure even if it "works")

- Oversell prevention that relies on an `if` in Python without a DB lock.
- Code she cannot explain line by line.
- One giant commit at the end.
- A made-up or vague PROMPTS.md.
- Claiming features that don't work.

## Constraints

- Python and Django, which is her strongest stack. She must edit it live in a walkthrough.
- Postgres is required for `SELECT ... FOR UPDATE`. SQLite is not acceptable, even for tests.
- Free hosting with no credit card: **Render** (web) and **Neon** (Postgres, a free tier that doesn't expire).
- Render's free tier sleeps after 15 minutes idle, so the first request is about 50 seconds. This is noted in the README.
- **The brief does not fix the API contract.** It specifies behaviour only, with no paths, payloads or status codes. The routes below are our choice and will be documented in the README so judges can drive them.
- **The brief explicitly accepts "a row lock"** as a G1 database guarantee. Locking the event row with `SELECT ... FOR UPDATE` and counting under that lock is the DB guarantee. The check runs while Postgres holds the lock, so no other transaction can interleave.
- **Who writes the code:** Claude Code writes it in small steps. Vyshnavi reads each step, asks about anything unclear, runs the tests and makes the commit. Each plan step ends at a commit and flags any likely PROMPTS.md moment.

## Approaches considered

1. **Lock the event row, then count. (Chosen by Vyshnavi.)** Every hold or booking is a `Reservation` row. Taking seats runs `select_for_update()` on the `Event` row inside `transaction.atomic()`, sums the active reservations, and inserts only if enough seats are free. Availability is always derived from rows, so G5 holds by construction. Expiry is a timestamp comparison, so G2 needs no job. The cost is that writes to one event are serialised, which is fine at this scale.
2. **Counter column with a conditional UPDATE.** `UPDATE event SET remaining = remaining - n WHERE remaining >= n` with a rows-affected check. It is faster under heavy contention. The catch is that every cancel and expiry must give seats back exactly once, which is easy to double-release or lose, and that risks G5. It is also more to explain. Rejected.
3. **Serializable isolation with retry.** This is correct but needs retry loops and is harder to reason about live. Rejected.

## Data model

**User:** Django's built-in `auth.User`.

**Event**
- `name` (non-empty, max 200)
- `capacity` (positive int, 1 to 100000, DB `CheckConstraint`)
- `organiser` (FK User)
- `created_at`

**Reservation:** one row per hold. A hold becomes a booking by changing status, so it is never a new row.
- `event` (FK), `user` (FK)
- `seats`: 1 to `MAX_SEATS_PER_HOLD` (10), with a DB `CheckConstraint seats >= 1`
- `status`: `HELD | CONFIRMED | CANCELLED | EXPIRED`
- `expires_at` (set when held: now + `HOLD_TTL_SECONDS`, default 120)
- `idempotency_key` (nullable string, set on confirm)
- `created_at`, `confirmed_at`, `cancelled_at`
- Unique constraint on `(user, idempotency_key)` where the key is not null.

**Active** means `status = CONFIRMED`, or `status = HELD AND expires_at > now`.

`available(event) = capacity - SUM(seats of active reservations)`. This is one query, used everywhere, so G5 has a single source of truth.

## The critical operations

Every operation that changes seat ownership takes the **event row lock first**, then the reservation lock. The order is always the same, which avoids deadlocks.

**Clock rule:** `now = timezone.now()`, the Python clock, is read **after** the lock is acquired and passed into every availability or expiry check. Never use Postgres `now()` or `CURRENT_TIMESTAMP`. Those return the transaction's *start* time, so a request that waited on the lock would treat an expired hold as still active, which reopens the oversell race.

**Fairness (our call):** a user may have at most `MAX_SEATS_PER_USER_PER_EVENT` (10) active seats per event, counted under the same event lock. A hold that would exceed this returns 409. Otherwise allocation is first come, first served in lock order.

**Events cannot be edited or deleted (our call).** Capacity is fixed at creation, as the brief says, so a capacity change can never undercut existing holds.

### Hold: `POST /api/events/{id}/holds` with `{seats}`

1. Validate that `seats` is an int in 1..10. Otherwise return 400 (this covers zero, negative, non-int and overflow).
2. Inside `transaction.atomic()`:
   - `Event.objects.select_for_update().get(id=...)` (404 if missing).
   - Compute `available`.
   - If `seats > available`, return 409 "not enough seats".
   - Otherwise create a `HELD` reservation with `expires_at`.
3. Return 201 with the reservation, including `expires_at` and `seconds_left`.

### Confirm: `POST /api/reservations/{id}/confirm` with header `Idempotency-Key`

1. A missing or blank key returns 400.
2. **Replay check:** if a reservation with `(request.user, key)` exists, return it with 200 and do nothing else. If that key belongs to a different reservation id, return 409 (the key was reused for another hold).
3. Inside `transaction.atomic()`:
   - Lock the event row, then lock the reservation with `select_for_update()`, filtered by `user=request.user`. Not found returns 404, which covers G4.
   - If the reservation is already `CONFIRMED` with this same key, return it with 200 (an idempotent outcome).
   - If it is `CANCELLED`, or `EXPIRED`, or `HELD` with `expires_at <= now`, return 410 "hold expired or cancelled".
   - Otherwise set `CONFIRMED`, `confirmed_at` and `idempotency_key`. Return 201.
4. **Race on the key.** Two identical confirms for the same reservation run one after the other because of the event lock. The second sees `CONFIRMED` with the same key and returns 200.

   The unique `(user, idempotency_key)` constraint is the last line of defence for one case: the same key sent to two *different* reservations at once. The `save()` runs inside a savepoint, with a nested `atomic()`, so the outer transaction is not left broken. On `IntegrityError` the request returns **409** "key already used for another reservation". It never returns the other reservation.

   Result: exactly one booking per key (G3).
5. **Replay semantics (our call).** A replay returns the stored reservation in its *current* state with 200. If it was cancelled after confirming, the replay shows `CANCELLED`. The key maps to one reservation forever, and a replay never re-confirms or creates anything.
6. **A confirmed reservation with a different key** returns 409 "already confirmed with another key".

**Why confirm also locks the event.** Without that lock, this sequence can happen:
- A confirm that started just before the hold expired is still running.
- A new hold on the same event sees the old hold as expired and takes its seats.
- The confirm then commits, and the event is oversold.

Locking the event makes hold and confirm on the same event take turns, so this cannot happen. (This is a likely PROMPTS.md entry.)

### Cancel: `POST /api/reservations/{id}/cancel`

- Lock the event, then the reservation, filtered by owner (404 if not theirs).
- If the reservation is `HELD`, active or not, or `CONFIRMED`, set it to `CANCELLED` and return 200.
- If it is already `CANCELLED` or `EXPIRED`, return 200 with the current state, so a repeated cancel is harmless.

### Expiry (G2)

- **Lazy:** active-ness is decided by `expires_at > now` in every availability query. Seats come back the instant the TTL passes, with no job required.
- **Cosmetic cleanup:** reads of "my reservations" and the event detail mark stale `HELD` rows as `EXPIRED`. A `manage.py expire_holds` command does the same. Neither of these affects correctness.

## API

All endpoints are under `/api/`, use JSON, and use DRF.

**Auth:** session (for the HTML pages) plus DRF Token (for scripts and judges).

| Method | Path | Notes |
|---|---|---|
| POST | `/api/auth/signup` | username and password. Returns a token. |
| POST | `/api/auth/login` | Returns a token. |
| GET | `/api/events` | Each event has capacity, held, confirmed, available. Requires sign-in. |
| POST | `/api/events` | `{name, capacity}`. The creator becomes the organiser. |
| GET | `/api/events/{id}` | Same counts. |
| POST | `/api/events/{id}/holds` | `{seats}` |
| POST | `/api/reservations/{id}/confirm` | `Idempotency-Key` header |
| POST | `/api/reservations/{id}/cancel` | |
| GET | `/api/me/reservations` | Own holds and bookings only. |

Errors are JSON `{"error": "..."}` with the status codes above.

## Pages (Django templates)

- Sign up and log in.
- Events list with live availability, plus a create-event form.
- Event detail with a hold form.
- My bookings: holds with a countdown (small JS) and Confirm and Cancel buttons. The JS creates a UUID idempotency key per confirm click and reuses it on retry.

The pages call the same service functions as the API. Seat logic lives in one place, `booking/services.py`.

## Testing

- Django tests run on **Postgres**, locally on Postgres 18 via Homebrew.
- **Unit and API tests:** validation, owner checks (G4), confirm replay (G3), expiry (G2, by setting `expires_at` in the past), and reconciliation (G5).
- **Concurrency test** (`TransactionTestCase`): about 50 threads try to hold 1 seat on a capacity-10 event. Exactly 10 succeed and `available == 0`. A second test races two confirms with the same key and gets exactly one booking.
- **`scripts/hammer.py`:** fires concurrent hold requests at any URL (local or deployed) and prints how many succeeded vs capacity.

## Deployment

- **Render** web service: `gunicorn`, with `whitenoise` for static files. `build.sh` runs `pip install`, `collectstatic` and `migrate`.
- **Neon** Postgres, connected through the `DATABASE_URL` env var (`dj-database-url`).
- **Settings from env:** `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DATABASE_URL`, `HOLD_TTL_SECONDS`.
- `.env.example` is committed. The real `.env` is not.

## Process

- Repo: `github.com/vyshnavigl123/<repo>`, **private** until the deadline, then made public.
- Small commits after each working step.
- PROMPTS.md has dated entries: the ask, what the AI produced, what was wrong, the fix, and a commit link. There are at least 5, and at least 2 about concurrency, idempotency or auth. Vyshnavi writes these in her own words.

## Calls made without asking (check these)

- Max 10 seats per hold, and max 10 active seats per user per event.
- Events can't be edited or deleted after creation.
- Any signed-in user can create an event and becomes its organiser.
- Someone else's reservation id returns 404, not 403. The server refuses it without revealing that it exists.
- A confirm replayed after a cancel returns the reservation as `CANCELLED` (200) and never re-books.
- Hold TTL is 120 seconds.

## Left to the builder

- Exact file layout inside the Django project and the template styling.
- HTTP status details not listed above. Keep them consistent and document them in the README.
- The repo name.
