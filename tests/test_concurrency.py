"""Real concurrency: many threads, each with its own database connection, racing at the same instant.

transaction=True makes pytest-django commit for real (no wrapping test transaction), so the threads see each
other's rows and the row lock actually has something to protect.
"""
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection
from django.utils import timezone

from booking.errors import BookingError, Gone, NotEnoughSeats, UserSeatLimit
from booking.models import Reservation
from booking.services import cancel_reservation, confirm_hold, place_hold, seat_counts

pytestmark = pytest.mark.django_db(transaction=True)


def race(n, fn):
    """Run fn(i) in n threads released together by a barrier. Returns each call's result or raised exception."""
    barrier = threading.Barrier(n)

    def run(i):
        try:
            barrier.wait()
            return fn(i)
        except Exception as exc:  # collect, don't crash the pool
            return exc
        finally:
            connection.close()  # each thread has its own DB connection

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(run, range(n)))


def test_50_threads_capacity_10(make_user, make_event):
    event = make_event(capacity=10)
    users = [make_user() for _ in range(50)]

    results = race(50, lambda i: place_hold(users[i], event.id, 1))

    successes = [r for r in results if isinstance(r, Reservation)]
    sold_out = [r for r in results if isinstance(r, NotEnoughSeats)]
    assert len(successes) == 10, results
    assert len(sold_out) == 40
    assert seat_counts(event, timezone.now())["available"] == 0


def test_last_seat_two_buyers(make_user, make_event):
    event = make_event(capacity=1)
    users = [make_user(), make_user()]

    results = race(2, lambda i: place_hold(users[i], event.id, 1))

    assert sum(isinstance(r, Reservation) for r in results) == 1
    assert sum(isinstance(r, NotEnoughSeats) for r in results) == 1


def test_parallel_confirms_same_key(user, make_event):
    event = make_event(capacity=5)
    hold = place_hold(user, event.id, 2)

    results = race(10, lambda i: confirm_hold(user, hold.id, "same-key"))

    assert not [r for r in results if isinstance(r, Exception)], results
    assert {booking.id for booking, _ in results} == {hold.id}
    assert sum(created for _, created in results) == 1
    assert Reservation.objects.filter(status=Reservation.Status.CONFIRMED).count() == 1
    assert seat_counts(event, timezone.now()) == {"capacity": 5, "held": 0, "confirmed": 2, "available": 3}


def raw_seats_in_use(event_id):
    """Independent check straight from SQL (not via seat_counts), so a bug there can't hide a bug here."""
    with connection.cursor() as cur:
        cur.execute(
            """SELECT COALESCE(SUM(seats), 0) FROM booking_reservation
               WHERE event_id = %s AND (status = 'CONFIRMED' OR (status = 'HELD' AND expires_at > %s))""",
            [event_id, timezone.now()],
        )
        return cur.fetchone()[0]


def test_mixed_seat_sizes_never_exceed_capacity(make_user, make_event):
    event = make_event(capacity=10)
    sizes = [1, 2, 3, 4] * 8  # 32 buyers asking for 80 seats in total
    users = [make_user() for _ in sizes]

    results = race(len(sizes), lambda i: place_hold(users[i], event.id, sizes[i]))

    won = sum(r.seats for r in results if isinstance(r, Reservation))
    assert 0 < won <= 10
    assert not [r for r in results if not isinstance(r, (Reservation, NotEnoughSeats))], results
    assert raw_seats_in_use(event.id) == won == seat_counts(event, timezone.now())["held"]


def test_one_user_racing_past_their_seat_cap(user, make_event):
    """One user fires 6 parallel holds of 3 seats; the per-user cap of 10 allows exactly 3 of them."""
    event = make_event(capacity=50)

    results = race(6, lambda i: place_hold(user, event.id, 3))

    assert sum(isinstance(r, Reservation) for r in results) == 3
    assert sum(isinstance(r, UserSeatLimit) for r in results) == 3
    assert raw_seats_in_use(event.id) == 9


def test_confirm_and_cancel_at_the_same_instant(user, make_event):
    """Whichever wins, the hold ends CANCELLED, nothing errors unexpectedly, and every seat comes back."""
    event = make_event(capacity=5)
    for round_no in range(15):
        h = place_hold(user, event.id, 2)
        ops = [lambda: confirm_hold(user, h.id, f"k-{round_no}"), lambda: cancel_reservation(user, h.id)]

        results = race(2, lambda i: ops[i]())

        unexpected = [r for r in results if isinstance(r, Exception) and not isinstance(r, Gone)]
        assert not unexpected, results
        h.refresh_from_db()
        assert h.status == Reservation.Status.CANCELLED
        assert seat_counts(event, timezone.now())["available"] == 5


def test_soak_random_traffic_never_oversells(make_user, make_event, settings):
    """12 users x 30 random actions (hold / confirm / cancel), with 1-second holds so expiry happens mid-run.
    A watcher thread checks the no-oversell rule over and over WHILE the traffic runs."""
    settings.HOLD_TTL_SECONDS = 1
    capacity = 15
    event = make_event(capacity=capacity)
    users = [make_user() for _ in range(12)]
    stop = threading.Event()
    worst = []

    def watcher():
        try:
            while not stop.is_set():
                worst.append(raw_seats_in_use(event.id))
        finally:
            connection.close()

    def traffic(i):
        rng = random.Random(i)
        mine = []
        for step in range(30):
            action = rng.choice(["hold", "hold", "confirm", "cancel"])
            try:
                if action == "hold":
                    mine.append(place_hold(users[i], event.id, rng.randint(1, 3)).id)
                elif mine and action == "confirm":
                    confirm_hold(users[i], rng.choice(mine), f"u{i}-s{step}")
                elif mine:
                    cancel_reservation(users[i], rng.choice(mine))
            except BookingError:
                pass  # sold out / cap / expired / conflict are all legal answers
            if step % 10 == 9:
                time.sleep(0.4)  # let some holds expire
        return True

    watch = threading.Thread(target=watcher)
    watch.start()
    try:
        results = race(len(users), traffic)
    finally:
        stop.set()
        watch.join()

    assert results == [True] * len(users), results   # no unexpected exception in any thread
    assert worst and max(worst) <= capacity, max(worst)
    c = seat_counts(event, timezone.now())
    assert c["held"] + c["confirmed"] == raw_seats_in_use(event.id)
    assert c["available"] == capacity - c["held"] - c["confirmed"] >= 0
