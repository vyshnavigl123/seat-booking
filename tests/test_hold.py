from datetime import timedelta

import pytest
from django.utils import timezone

from booking.errors import InvalidInput, NotEnoughSeats, NotFound, UserSeatLimit
from booking.models import Reservation
from booking.services import place_hold, seat_counts


def counts(event):
    return seat_counts(event, timezone.now())


def expire(reservation):
    Reservation.objects.filter(pk=reservation.pk).update(expires_at=timezone.now() - timedelta(seconds=1))


def test_hold_reduces_available(user, make_event):
    event = make_event(capacity=5)
    hold = place_hold(user, event.id, 2)
    assert hold.status == Reservation.Status.HELD
    assert hold.expires_at > timezone.now()
    assert counts(event) == {"capacity": 5, "held": 2, "confirmed": 0, "available": 3}


def test_hold_ttl_is_120_seconds(user, make_event):
    before = timezone.now()
    hold = place_hold(user, make_event().id, 1)
    ttl = (hold.expires_at - before).total_seconds()
    assert 119 <= ttl <= 121


def test_hold_more_than_available_raises(user, make_event):
    event = make_event(capacity=3)
    with pytest.raises(NotEnoughSeats):
        place_hold(user, event.id, 4)
    assert counts(event)["available"] == 3


def test_last_seats_then_sold_out(make_user, make_event):
    event = make_event(capacity=3)
    place_hold(make_user(), event.id, 3)
    with pytest.raises(NotEnoughSeats):
        place_hold(make_user(), event.id, 1)


@pytest.mark.parametrize("bad", [0, -1, 11, 10**12, "3", 2.5, True, None])
def test_invalid_seats_rejected(user, make_event, bad):
    event = make_event()
    with pytest.raises(InvalidInput):
        place_hold(user, event.id, bad)
    assert Reservation.objects.count() == 0


def test_expired_hold_frees_seats(make_user, make_event):
    event = make_event(capacity=2)
    first = place_hold(make_user(), event.id, 2)
    expire(first)
    assert counts(event)["available"] == 2
    place_hold(make_user(), event.id, 2)  # the seats are bookable again (G2)
    assert counts(event)["available"] == 0


def test_user_cap_counts_only_active(user, make_event):
    event = make_event(capacity=50)
    first = place_hold(user, event.id, 10)
    with pytest.raises(UserSeatLimit):
        place_hold(user, event.id, 1)
    expire(first)
    place_hold(user, event.id, 10)  # an expired hold no longer counts toward the per-user cap


def test_unknown_event_raises_not_found(user):
    with pytest.raises(NotFound):
        place_hold(user, 999999, 1)


def test_counts_reconcile(make_user, make_event):
    """G5: available = capacity - held - confirmed, exactly."""
    event = make_event(capacity=20)
    place_hold(make_user(), event.id, 3)
    confirmed = place_hold(make_user(), event.id, 4)
    Reservation.objects.filter(pk=confirmed.pk).update(status=Reservation.Status.CONFIRMED)
    expire(place_hold(make_user(), event.id, 5))
    cancelled = place_hold(make_user(), event.id, 2)
    Reservation.objects.filter(pk=cancelled.pk).update(status=Reservation.Status.CANCELLED)
    c = counts(event)
    assert c == {"capacity": 20, "held": 3, "confirmed": 4, "available": 13}
    assert c["available"] == c["capacity"] - c["held"] - c["confirmed"]
