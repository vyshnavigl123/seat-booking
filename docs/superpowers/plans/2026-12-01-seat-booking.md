# Seat Booking Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A deployed Django and Postgres booking backend that never oversells, releases expired holds, confirms idempotently and enforces ownership.

**Architecture:**
- One Django project, `config`, with two apps:
  - `accounts`: signup, login, tokens.
  - `booking`: events, reservations, API, pages.
- All seat logic lives in `booking/services.py`. It locks the event row with `select_for_update()`, then counts active reservations.
- The API (DRF) and the HTML pages are thin wrappers around the services.

**Tech Stack:**
- Python 3.12+ (local 3.14), Django 5.x, Django REST Framework.
- psycopg 3, dj-database-url, gunicorn, whitenoise.
- pytest and pytest-django.
- Postgres: 18 locally, Neon in production. Render for hosting.

**Spec:** `docs/superpowers/specs/2026-12-01-seat-booking-design.md`. Read it first. The "critical operations" and "clock rule" sections are binding.

## Global Constraints

- Postgres everywhere, tests included. Never SQLite.
- Settings come from env: `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `DATABASE_URL`, `HOLD_TTL_SECONDS` (default 120).
- Constants in `config/settings.py`:
  - `HOLD_TTL_SECONDS = int(env("HOLD_TTL_SECONDS", 120))`
  - `MAX_SEATS_PER_HOLD = 10`
  - `MAX_SEATS_PER_USER_PER_EVENT = 10`
  - `MAX_EVENT_CAPACITY = 100000`
- Lock order is always Event, then Reservation.
- `now = timezone.now()` is read after acquiring the lock. Never DB `now()`.
- Someone else's reservation returns 404. Errors are JSON `{"error": "<message>"}`.
- Each task ends with Vyshnavi reading the diff, running tests and committing. Commits are small, and messages are imperative and in her words.
- PROMPTS.md moments are flagged with **[PROMPTS]**. She writes those entries herself.

## Review Focus

1. **Hold `seats` sent as `true`, `"3"`, `2.5`, `-1`, `0`, `11` or `10**12`.** Each returns 400. `bool` is a subclass of `int` in Python, so `true` must be rejected explicitly. Tested in Task 3.
2. **Event `capacity` of `0`, `-5`, `"ten"` or `100001`.** Each returns 400 with no event created. Tested in Task 6.
3. **Confirm when `expires_at == now` exactly.** This returns 410, because a hold is active only while `expires_at > now`. Tested in Task 4.
4. **Expired holds count toward the per-user cap.** They must not. A user whose 10-seat hold expired can hold again. Tested in Task 3.
5. **Unauthenticated requests to any booking endpoint.** These return 401 or 403, never 500. An over-long `Idempotency-Key` (more than 255 characters) returns 400. Tested in Task 6.

---

### Task 1: Project scaffold, Postgres, GitHub repo

**Files:**
- Create: `requirements.txt`, `.gitignore`, `.env.example`, `pytest.ini`, `manage.py`, `config/{__init__,settings,urls,wsgi}.py`, `accounts/`, `booking/` (via `startapp`), `tests/test_smoke.py`

**Interfaces:**
- Produces: the settings constants listed in Global Constraints. `DATABASES` comes from `dj_database_url.config(default="postgres://localhost/seatbook")`. `INSTALLED_APPS` includes `rest_framework`, `rest_framework.authtoken`, `accounts` and `booking`.

- [ ] **Step 1:** `python3 -m venv .venv && source .venv/bin/activate`. Write `requirements.txt` with django, djangorestframework, psycopg[binary], dj-database-url, gunicorn, whitenoise, pytest, pytest-django and python-dotenv. Then `pip install -r requirements.txt`.
- [ ] **Step 2:** `createdb seatbook`, then `django-admin startproject config .`, `python manage.py startapp accounts` and `python manage.py startapp booking`.
- [ ] **Step 3:** Wire the settings: env vars loaded via python-dotenv, whitenoise middleware, the DRF default auth (Session and Token), default permission `IsAuthenticated`, `TIME_ZONE="Asia/Kolkata"` and `USE_TZ=True`.
- [ ] **Step 4:** Write `.gitignore` covering `.venv/`, `.env`, `__pycache__/`, `staticfiles/` and `*.sqlite3`. Write `.env.example` with every env var.
- [ ] **Step 5:** Write `tests/test_smoke.py::test_db_is_postgres`, asserting `connection.vendor == "postgresql"`. Run `pytest -q`. Expected: 1 passed.
- [ ] **Step 6:** Vyshnavi creates `PROMPTS.md` with her first two entries, dated 2026-12-01. These are the two design bugs the review caught: the DB `now()` clock and the reused-key 409.
- [ ] **Step 7:** Commit with the design doc, plan and PROMPTS.md: `git add . && git commit -m "Set up Django project on Postgres"`.
- [ ] **Step 8:** `gh repo create seat-booking --private --source . --push`. Check that `gh repo view --json visibility` shows `PRIVATE`.

### Task 2: Models and DB constraints

**Files:**
- Modify: `booking/models.py`
- Create: `booking/migrations/0001_initial.py` (generated), `tests/test_models.py`

**Interfaces:**
- Produces:
  - `Event(name: CharField(200), capacity: PositiveIntegerField, organiser: FK(User), created_at)`
  - `Reservation(event: FK(Event, related_name="reservations"), user: FK(User), seats: PositiveSmallIntegerField, status: CharField(choices=Reservation.Status), expires_at, idempotency_key: CharField(255, null=True), created_at, confirmed_at: null, cancelled_at: null)`
  - `Reservation.Status` is a TextChoices: `HELD`, `CONFIRMED`, `CANCELLED`, `EXPIRED`.
  - `Reservation.objects.active(now) -> QuerySet` returns `CONFIRMED`, plus `HELD` with `expires_at > now`.
- Constraints:
  - `CheckConstraint(capacity >= 1 AND capacity <= 100000)` named `event_capacity_range`.
  - `CheckConstraint(seats >= 1)` named `reservation_seats_positive`.
  - `UniqueConstraint(user, idempotency_key, condition=idempotency_key IS NOT NULL)` named `uniq_user_idem_key`.
  - Index on `(event, status, expires_at)`.

- [ ] **Step 1:** Tests in `tests/test_models.py`:
  - `test_capacity_zero_rejected_by_db` (IntegrityError)
  - `test_seats_zero_rejected_by_db` (IntegrityError)
  - `test_same_user_same_key_twice_rejected` (IntegrityError)
  - `test_active_excludes_expired_and_cancelled`: create one each of `CONFIRMED`, `HELD`-future, `HELD`-past (`expires_at=now-1s`) and `CANCELLED`, then assert `active(now)` returns exactly the first two.
- [ ] **Step 2:** `pytest tests/test_models.py -q`. Expected: FAIL (models missing).
- [ ] **Step 3:** Implement the models, then run `python manage.py makemigrations booking`.
- [ ] **Step 4:** `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: "Add Event and Reservation models with DB constraints".

### Task 3: `seat_counts` and `place_hold` (G1, G5)

**Files:**
- Create: `booking/services.py`, `booking/errors.py`, `tests/test_hold.py`

**Interfaces:**
- Produces, in `booking/errors.py`: `BookingError(Exception)` with `.status: int` and `.message: str`. Subclasses:
  - `InvalidInput` (400)
  - `NotFound` (404)
  - `NotEnoughSeats` (409)
  - `UserSeatLimit` (409)
  - `Conflict` (409)
  - `Gone` (410)
- Produces, in `booking/services.py`:
  - `seat_counts(event: Event, now: datetime) -> dict` with keys `capacity`, `held`, `confirmed`, `available`. One aggregate query using `Sum` with filters. `available = capacity - held - confirmed`.
  - `validate_seats(value) -> int`. Raises `InvalidInput` unless `type(value) is int` and `1 <= value <= MAX_SEATS_PER_HOLD`.
  - `place_hold(user: User, event_id: int, seats) -> Reservation`. Steps: validate, then `transaction.atomic()`, then `Event.objects.select_for_update().get(pk=event_id)` (`NotFound`), then `now = timezone.now()`, then check availability (`NotEnoughSeats`), then check the user's active seats on this event plus `seats <= MAX_SEATS_PER_USER_PER_EVENT` (`UserSeatLimit`), then create `HELD` with `expires_at = now + timedelta(seconds=HOLD_TTL_SECONDS)`.

- [ ] **Step 1:** Tests:
  - `test_hold_reduces_available`: capacity 5, hold 2, then counts are `{"capacity":5,"held":2,"confirmed":0,"available":3}`.
  - `test_hold_more_than_available_raises`: capacity 3, hold 4, raises `NotEnoughSeats`.
  - `test_invalid_seats_rejected`: parametrized over `[0, -1, 11, 10**12, "3", 2.5, True, None]`, each raising `InvalidInput`.
  - `test_expired_hold_frees_seats`: capacity 2, hold 2, set `expires_at=now-1s`, then `available == 2` and a new hold of 2 succeeds.
  - `test_user_cap_counts_only_active`: hold 10, then hold 1 more raises `UserSeatLimit`. Expire the first, then hold 10 succeeds.
  - `test_unknown_event_raises_not_found`.
- [ ] **Step 2:** Run the tests. Expected: FAIL (import errors).
- [ ] **Step 3:** Implement the errors and services as specified.
- [ ] **Step 4:** `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: "Add hold service with event row lock".

**[PROMPTS]** Ask the AI why `type(value) is int` and not `isinstance`. The `True` case is a real catch.

### Task 4: `confirm_hold` and `cancel_reservation` (G3, G4)

**Files:**
- Modify: `booking/services.py`
- Create: `tests/test_confirm_cancel.py`

**Interfaces:**
- Consumes: `seat_counts` and the errors from Task 3.
- Produces:
  - `confirm_hold(user, reservation_id: int, key: str) -> tuple[Reservation, bool]`, where the bool is `created`. Follow spec steps 1 to 6 exactly:
    - A blank or missing key, or one over 255 characters, raises `InvalidInput`.
    - Replay lookup on `(user, key)`: if it's the same id, return `(r, False)`. If it's a different id, raise `Conflict`.
    - Lock the event (fetched via `Reservation.event_id` without a lock first), then lock the reservation filtered by `user`. A miss raises `NotFound`.
    - `now = timezone.now()`.
    - `CONFIRMED` with the same key returns `(r, False)`. `CONFIRMED` with another key raises `Conflict`.
    - `CANCELLED`, `EXPIRED`, or `HELD` with `expires_at <= now` raises `Gone`.
    - Otherwise save as `CONFIRMED` inside a nested `atomic()` (savepoint). An `IntegrityError` there raises `Conflict`.
  - `cancel_reservation(user, reservation_id: int) -> Reservation`. Lock the event, then the reservation (by owner, else `NotFound`). If it's `HELD` or `CONFIRMED`, set `CANCELLED` and `cancelled_at`. If it's already `CANCELLED` or `EXPIRED`, return it unchanged.

- [ ] **Step 1:** Tests:
  - `test_confirm_creates_booking`: returns `created=True` and status `CONFIRMED`. Counts show `held=0, confirmed=n`.
  - `test_confirm_retry_same_key_returns_same_booking`: called twice, it gives the same id, `created` is `True` then `False`, and there is exactly 1 `CONFIRMED` row.
  - `test_same_key_on_other_reservation_conflicts`: raises `Conflict`.
  - `test_confirm_at_exact_expiry_is_gone`: patch `timezone.now` to return `expires_at`, then expect `Gone`.
  - `test_other_user_cannot_confirm_or_cancel`: both raise `NotFound`, and the reservation is unchanged.
  - `test_cancel_confirmed_returns_seats`: `available` goes back to capacity.
  - `test_cancel_twice_is_harmless`.
  - `test_replay_after_cancel_returns_cancelled`: confirm, cancel, then confirm with the same key gives `(r, False)` with status `CANCELLED`.
  - `test_blank_or_long_key_rejected`: `""`, `"   "`, `"x"*256`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: "Add idempotent confirm and owner-only cancel".

**[PROMPTS]** Why confirm locks the event row: the expiry race. This is in the spec. Write it up with this commit's link.

### Task 5: Real concurrency tests (G1, G3 under load)

**Files:**
- Create: `tests/test_concurrency.py`

**Interfaces:**
- Consumes: `place_hold`, `confirm_hold` and `seat_counts`.

- [ ] **Step 1:** Write the tests using `@pytest.mark.django_db(transaction=True)`. Each thread calls `connection.close()` in a `finally` block.
  - `test_50_threads_capacity_10`: 50 users, each holding 1 seat on a capacity-10 event via `ThreadPoolExecutor(max_workers=50)` started behind a `threading.Barrier(50)`. Assert exactly 10 successes, 40 `NotEnoughSeats`, and `seat_counts(...)["available"] == 0`.
  - `test_parallel_confirms_same_key`: 10 threads confirm the same hold with the same key. Exactly 1 `CONFIRMED` row, every thread gets the same id, and exactly one has `created=True`.
  - `test_last_seat_two_buyers`: capacity 1, 2 threads. Exactly one succeeds.
- [ ] **Step 2:** `pytest tests/test_concurrency.py -q`. Expected: PASS.
- [ ] **Step 3: Prove the lock matters.** Temporarily remove `select_for_update()` from `place_hold` and re-run. Expected: FAIL, with more than 10 successes. Restore the lock and re-run. Expected: PASS.
- [ ] **Step 4:** Commit: "Add concurrency tests for oversell and idempotency".

**[PROMPTS]** Record the Step 3 result. It's the strongest evidence for G1.

### Task 6: Auth and JSON API

**Files:**
- Create: `accounts/api.py`, `accounts/urls.py`, `booking/serializers.py`, `booking/api.py`, `booking/urls.py`, `tests/test_api.py`
- Modify: `config/urls.py`

**Interfaces:**
- Consumes: all services and errors.
- Produces: the routes from the spec's API table:
  - `POST /api/auth/signup` and `POST /api/auth/login` return `{"token": str, "username": str}`. Signup uses Django password validators, and a duplicate username returns 400.
  - `GET/POST /api/events` and `GET /api/events/<id>`. Each event is `{id, name, capacity, held, confirmed, available, organiser}`.
  - `POST /api/events/<id>/holds` takes `{seats}` and returns 201 with a reservation.
  - `POST /api/reservations/<id>/confirm` takes the `Idempotency-Key` header and returns 201 if created, 200 on replay.
  - `POST /api/reservations/<id>/cancel` returns 200.
  - `GET /api/me/reservations`.
  - A reservation looks like `{id, event_id, event_name, seats, status, expires_at, seconds_left, idempotency_key, created_at, confirmed_at, cancelled_at}`.
  - A DRF exception handler (`booking/api.py:exception_handler`) maps `BookingError` to `{"error": msg}` with `.status`.

- [ ] **Step 1:** Tests using DRF `APIClient` and tokens:
  - `test_signup_login_flow`
  - `test_create_event_validation`: parametrized over capacity `0, -5, "ten", 100001`, each returning 400, and `Event.objects.count()==0`.
  - `test_full_flow_hold_confirm_cancel`: check status codes and the counts in `GET /api/events/<id>`.
  - `test_confirm_replay_returns_200_same_body`
  - `test_other_users_reservation_404`: on confirm and on cancel.
  - `test_me_reservations_only_mine`
  - `test_unauthenticated_gets_401_or_403`: every booking route.
  - `test_long_idempotency_key_400`
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the API views as thin wrappers over the services.
- [ ] **Step 4:** `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit: "Add REST API for auth, events and reservations".

### Task 7: HTML pages and expiry cleanup

**Files:**
- Create:
  - `accounts/views.py`
  - `templates/base.html`, `templates/accounts/{login,signup}.html`
  - `booking/views.py`
  - `templates/booking/{event_list,event_detail,my_bookings}.html`
  - `static/js/bookings.js`
  - `booking/management/commands/expire_holds.py`
  - `tests/test_pages.py`
- Modify: `booking/services.py` (add `expire_stale_holds`), `config/urls.py`

**Interfaces:**
- Produces:
  - `expire_stale_holds(now: datetime, user: User | None = None, event: Event | None = None) -> int` sets `HELD` rows with `expires_at <= now` to `EXPIRED` and returns the count. It's cosmetic and doesn't touch counts.
  - Pages: `/` (event list plus create form), `/events/<id>/` (detail plus hold form), `/me/` (my bookings), `/login/`, `/signup/` and `/logout/`.
  - Page views call the services and show `BookingError.message` via Django messages.
  - `bookings.js` counts each hold down from `data-expires-at`. On Confirm, it creates `crypto.randomUUID()` once per hold, stores it in `sessionStorage` under `idem-<id>` so retries reuse it, and POSTs to the API with the CSRF token.

- [ ] **Step 1:** Tests:
  - `test_pages_require_login`: redirects to `/login/`.
  - `test_event_list_shows_available`
  - `test_hold_via_form_then_listed_on_me`
  - `test_expire_command_marks_expired`: `call_command("expire_holds")` turns a past `HELD` into `EXPIRED` and leaves `available` unchanged.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement the pages, the JS and the command. `/me/` calls `expire_stale_holds(now, user=request.user)` first.
- [ ] **Step 4:** `pytest -q`. Expected: all pass. Then `python manage.py runserver` and click through signup, create an event, hold, wait for the countdown, confirm, double-click confirm, and cancel.
- [ ] **Step 5:** Commit: "Add pages for events, holds and my bookings".

### Task 8: Deploy (Render + Neon) and load test live

**Files:**
- Create: `build.sh`, `render.yaml`, `scripts/hammer.py`

**Interfaces:**
- Produces: `scripts/hammer.py --base-url URL --users 50 --capacity 10`. It signs up N users, creates one event, fires N concurrent holds, then prints `successes=X capacity=Y available=Z` and exits 1 if `X > Y` or the counts don't reconcile.

- [ ] **Step 1:** `build.sh` runs `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`. `render.yaml` defines a web service with start command `gunicorn config.wsgi` and env vars from the dashboard.
- [ ] **Step 2:** Run `python scripts/hammer.py --base-url http://127.0.0.1:8000` against local runserver. Expected: `successes=10 capacity=10 available=0`.
- [ ] **Step 3:** Vyshnavi creates a Neon project (free) and a Render web service linked to her GitHub repo. She sets `DATABASE_URL`, `SECRET_KEY`, `DEBUG=False` and `ALLOWED_HOSTS`, then deploys.
- [ ] **Step 4:** Run hammer against the live URL. Expected: the same reconciliation. Open the site in a private window and do one full flow.
- [ ] **Step 5:** Commit: "Add deploy config and live load test script".

### Task 9: README, PROMPTS.md, submission

**Files:**
- Create: `README.md`
- Modify: `PROMPTS.md` (created in Task 1 or 3 by Vyshnavi and kept current)

- [ ] **Step 1:** README:
  - What it is.
  - The live URL plus a note about the 50-second cold start.
  - How the guarantees are met, G1 to G5, each pointing to code and tests.
  - The API table with status codes.
  - Exact local run steps (createdb, venv, `.env`, migrate, runserver, pytest).
  - Deploy steps.
  - What's not finished.
- [ ] **Step 2:** Check that PROMPTS.md has at least 5 dated entries with commit links, at least 2 of them about concurrency, idempotency or auth. Vyshnavi writes them.
- [ ] **Step 3:** Follow the README's run steps from a fresh clone in a temp dir. Expected: tests pass and the server starts.
- [ ] **Step 4:** Commit: "Add README". Push.
- [ ] **Step 5:** Vyshnavi fills in the submission form in her own words. After the deadline (5 Dec, 00:00 IST) she runs `gh repo edit --visibility public --accept-visibility-change-consequences`.
