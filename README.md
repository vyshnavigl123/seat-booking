# SeatSafe: limited-seat event booking

A booking backend for events with a fixed number of seats, like a concert, a bus or a workshop. It hands out exactly the seats that exist, even when many people try to book the last one at the same moment.

**Live app:** https://seat-booking-xzqi.onrender.com

The app runs on Render's free tier. After 15 minutes with no visitors it goes to sleep, so the **first page load can take about 50 seconds**. After that it is fast.

## What it does

- Sign up and log in, using web pages or the JSON API with a token.
- Create an event with a name and a fixed number of seats (1 to 100,000).
- See all events with live availability: how many seats are left, on hold and booked.
- **Hold** 1 to 10 seats. A hold lasts **2 minutes**, with a live countdown.
- **Confirm** a hold into a booking. Confirm is idempotent: retrying with the same key never books twice.
- **Cancel** a hold or a booking, and the seats go back. An expired hold also gives its seats back on its own.
- **My bookings** shows only your own holds and bookings.

## How each guarantee is met

| | Guarantee | How | Proof |
|---|---|---|---|
| G1 | No oversell, ever | Every hold, confirm and cancel first locks the event row with `SELECT ... FOR UPDATE` (Django `select_for_update()`). It then counts the seats in use and inserts only if enough are free. A second request for the same event waits for the lock, so it always sees the first one's seats. | `booking/services.py` (`lock_event`, `place_hold`); `tests/test_concurrency.py` |
| G2 | Holds release themselves | A hold counts only while `expires_at > now`. Seats come back the instant the 2 minutes pass, with no background job needed. Pages and `python manage.py expire_holds` mark old holds as `EXPIRED` for tidiness. | `Reservation.objects.active()`; `tests/test_hold.py::test_expired_hold_frees_seats` |
| G3 | Confirm is idempotent | The client sends an `Idempotency-Key` header. A repeat with the same key returns the stored booking (200) and never creates a second one. The same key on a *different* hold is refused (409). A database unique constraint on `(user, idempotency_key)` is the last line of defence. | `confirm_hold`; `tests/test_concurrency.py::test_parallel_confirms_same_key` |
| G4 | Owners only | Every confirm and cancel looks up the reservation **filtered by the logged-in user** on the server. Someone else's id returns 404, as if it does not exist. | `_own_event_id`; `tests/test_api.py::test_other_users_reservation_404` |
| G5 | The books reconcile | No separate counter is stored. `available = capacity - held - confirmed` is computed from the reservation rows in one query (`seat_counts`), so a seat can never be lost or counted twice. A confirmed hold is the same row with a new status. | `seat_counts`; `tests/test_hold.py::test_counts_reconcile` |

### Proof that the lock matters

I removed `select_for_update()` on purpose and ran the concurrency tests:

| Test | Without the lock | With the lock |
|---|---|---|
| 50 users race for 10 seats | **14 holds (oversold)** | exactly 10 |
| 2 users race for the last seat | **both got it** | exactly 1 |

### Time

The code uses Python's `timezone.now()`, read **after** taking the lock. Postgres `now()` is the time the transaction *started*, so a request that waited for the lock would think an expired hold was still active (see PROMPTS.md entry 1).

## API

Send JSON. Authenticate with `Authorization: Token <token>`, which you get from signup or login. Every error looks like `{"error": "message"}`.

| Method | Path | Body / headers | Success | Errors |
|---|---|---|---|---|
| POST | `/api/auth/signup` | `{"username", "password"}` | 201 `{token, username}` | 400 |
| POST | `/api/auth/login` | `{"username", "password"}` | 200 `{token, username}` | 400 |
| GET | `/api/events` | | 200 list of events | |
| POST | `/api/events` | `{"name", "capacity"}` | 201 event | 400 |
| GET | `/api/events/<id>` | | 200 event | 404 |
| POST | `/api/events/<id>/holds` | `{"seats": 1..10}` | 201 reservation | 400 bad seats, 404, 409 not enough seats or over your 10-seat limit |
| POST | `/api/reservations/<id>/confirm` | header `Idempotency-Key` | 201 new booking, 200 repeat | 400 no key, 404 not yours, 409 key reused, 410 expired or cancelled |
| POST | `/api/reservations/<id>/cancel` | | 200 | 404 not yours |
| GET | `/api/me/reservations` | | 200 your holds and bookings | |

Not logged in gives 403.

An **event** looks like: `{id, name, organiser, created_at, capacity, held, confirmed, available}`.

A **reservation** looks like: `{id, event_id, event_name, seats, status, expires_at, seconds_left, idempotency_key, created_at, confirmed_at, cancelled_at}`. `status` is one of `HELD`, `CONFIRMED`, `CANCELLED` or `EXPIRED`.

### Try it with curl

```bash
BASE=https://seat-booking-xzqi.onrender.com
TOKEN=$(curl -s -X POST $BASE/api/auth/signup -H 'Content-Type: application/json' \
  -d '{"username":"judge1","password":"Some-long-pass-42"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl -s -X POST $BASE/api/events -H "Authorization: Token $TOKEN" -H 'Content-Type: application/json' -d '{"name":"Demo","capacity":3}'
curl -s -X POST $BASE/api/events/1/holds -H "Authorization: Token $TOKEN" -H 'Content-Type: application/json' -d '{"seats":2}'
curl -s -X POST $BASE/api/reservations/1/confirm -H "Authorization: Token $TOKEN" -H 'Idempotency-Key: abc-123'
curl -s -X POST $BASE/api/reservations/1/confirm -H "Authorization: Token $TOKEN" -H 'Idempotency-Key: abc-123'   # same booking again
```

Replace the ids with the ones the responses return.

## Run it on your machine

You need Python 3.12 or newer and PostgreSQL 14 or newer. SQLite will not work, because the seat lock needs Postgres.

```bash
git clone https://github.com/vyshnavigl123/seat-booking.git
cd seat-booking
createdb seatbook
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # edit DATABASE_URL if your Postgres needs a user/password
python manage.py migrate
python manage.py runserver
```

Then open http://127.0.0.1:8000 and sign up.

### Run the tests

```bash
pytest
```

The tests need the same Postgres. Django creates and deletes its own test database. Expect **122 passed**.

### Check every requirement against the live app

```bash
python scripts/acceptance.py --base-url https://seat-booking-xzqi.onrender.com --wait-expiry
```

This runs 48 checks against the deployed site and prints PASS or FAIL for each one. It covers accounts, create, browse, hold, confirm, owners-only, cancel, my bookings, concurrency races, and a real 2-minute hold expiring. Drop `--wait-expiry` to skip the 2-minute wait. If the app is asleep, open it in a browser first.

### What the tests cover

| Brief item | Tests |
|---|---|
| Accounts, create, browse, hold, confirm, cancel/expire, my bookings | `tests/test_requirements.py` (one test per brief line, over HTTP), `tests/test_api.py`, `tests/test_pages.py` |
| G1 no oversell | `tests/test_concurrency.py`: 50-vs-10 race, last seat, mixed seat sizes, one user racing past their cap, and a random soak test that checks the rule *while* traffic runs |
| G2 holds release | `test_expired_hold_frees_seats`, `test_expired_hold_seats_rebookable_by_someone_else`, soak test with 1-second holds |
| G3 idempotent confirm | `test_parallel_confirms_same_key` (10 threads), `test_confirm_retry_returns_identical_stored_result`, `test_confirm_same_key_used_by_two_different_users_is_independent` |
| G4 owners only | `test_other_users_reservation_404`, `test_g4_stranger_cannot_cancel_a_confirmed_booking`, `test_g4_organiser_cannot_cancel_attendees_booking` |
| G5 books reconcile | `test_counts_reconcile`, `test_g5_books_reconcile_after_mixed_operations`, soak test cross-checked with raw SQL |
| Zero / negative / overflow / garbage input | `test_invalid_seats_rejected`, `test_hold_overflow_zero_negative_garbage_400`, `test_create_event_overflow_and_garbage_capacity_400`, `test_hold_form_encoded_or_non_json_body_is_400_not_500` |
| Races outside booking | `tests/test_signup_races.py` (same username at once, NUL characters) |

With `select_for_update()` removed, 5 of the 7 race tests fail. With it, they all pass.

### Load test (oversell check)

```bash
python scripts/hammer.py --base-url https://seat-booking-xzqi.onrender.com --users 50 --capacity 10
```

This signs up 50 users and makes them all hold 1 seat at the same instant on a 10-seat event. It then checks that exactly 10 succeeded and that the counts reconcile. Exit code 0 means pass.

For a local load test, run it against `gunicorn config.wsgi --workers 4 --threads 8`, not `runserver`. The dev server only queues 5 connections (see PROMPTS.md entry 4).

## Deploy (Render + Neon, free, no card)

1. **Database:** create a free project on [Neon](https://neon.tech). Copy the **direct** connection string, with connection pooling turned off.
2. **App:** on [Render](https://render.com), create a **New → Web Service** from this GitHub repo:
   - Build command: `./build.sh` (installs, collects static files, runs migrations)
   - Start command: `gunicorn config.wsgi --workers 2 --threads 4`
   - Instance type: Free
3. **Environment variables:**
   - `DATABASE_URL`: the Neon string
   - `SECRET_KEY`: a long random value
   - `DEBUG`: `False`
   - Optional: `HOLD_TTL_SECONDS` (default 120)

Render sets `RENDER_EXTERNAL_HOSTNAME` itself, and the settings add it to `ALLOWED_HOSTS`. The Python version comes from `.python-version` (3.13).

## Project layout

```
booking/services.py   all seat rules: lock, count, hold, confirm, cancel, expire
booking/models.py     Event, Reservation + database constraints
booking/api.py        JSON API (thin, calls services)
booking/views.py      HTML pages (thin, calls services)
accounts/             signup / login (API + pages)
static/js/bookings.js countdown + confirm/cancel with one idempotency key per hold
tests/                122 tests, including real multi-thread races
scripts/acceptance.py every requirement checked against a live URL
scripts/hammer.py     load test for any URL
docs/                 design doc, build plan, notes
PROMPTS.md            where the AI was wrong and what I did
```

## Design choices

- **Lock and count, not a counter column.** A `remaining` counter with `UPDATE ... WHERE remaining >= n` is faster under heavy load. But then every cancel and expiry must add seats back exactly once, which is easy to get wrong. Counting from the rows keeps G5 true by construction. The cost is that requests for the same event wait in line, which is fine at this scale.
- **One row per hold.** Confirming changes the row's status, so a seat is never in two tables.
- **Lock order is always event, then reservation**, so two requests can never deadlock.
- **Limits:** at most 10 seats per hold, and at most 10 active seats per person per event, so one user cannot grab a whole event.

## What is not finished

- No organiser role: any logged-in user can create an event. Events cannot be edited or deleted.
- No seat numbers or seat map, only a count.
- No email, password reset or payments.
- Expired holds are marked `EXPIRED` when someone views a page or runs `expire_holds`, not on a timer. The seat counts are always correct either way.
- Static files are not cache-busted, so after a redeploy a browser may keep an old `bookings.js` until it is refreshed.
- The free Render instance sleeps when idle (the slow first load).

## AI use

I built this with Claude Code. Where it was wrong and what I did about it is in [PROMPTS.md](PROMPTS.md).
