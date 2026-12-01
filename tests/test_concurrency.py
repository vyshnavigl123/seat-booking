"""Real concurrency: many threads, each with its own database connection, racing at the same instant.

transaction=True makes pytest-django commit for real (no wrapping test transaction), so the threads see each
other's rows and the row lock actually has something to protect.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection
from django.utils import timezone

from booking.errors import NotEnoughSeats
from booking.models import Reservation
from booking.services import confirm_hold, place_hold, seat_counts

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
