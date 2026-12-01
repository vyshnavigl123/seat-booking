from datetime import timedelta

import pytest
from django.utils import timezone

from booking.errors import Conflict, Gone, InvalidInput, NotFound
from booking.models import Reservation
from booking.services import cancel_reservation, confirm_hold, place_hold, seat_counts

S = Reservation.Status


def counts(event):
    return seat_counts(event, timezone.now())


@pytest.fixture
def event(make_event):
    return make_event(capacity=10)


@pytest.fixture
def hold(user, event):
    return place_hold(user, event.id, 3)


def test_confirm_creates_booking(user, event, hold):
    booking, created = confirm_hold(user, hold.id, "key-1")
    assert created is True
    assert booking.id == hold.id
    assert booking.status == S.CONFIRMED
    assert booking.confirmed_at is not None
    assert counts(event) == {"capacity": 10, "held": 0, "confirmed": 3, "available": 7}


def test_confirm_retry_same_key_returns_same_booking(user, hold):
    first, created1 = confirm_hold(user, hold.id, "key-1")
    second, created2 = confirm_hold(user, hold.id, "key-1")
    assert (created1, created2) == (True, False)
    assert first.id == second.id
    assert Reservation.objects.filter(status=S.CONFIRMED).count() == 1


def test_same_key_on_other_reservation_conflicts(user, event, hold):
    other = place_hold(user, event.id, 1)
    confirm_hold(user, hold.id, "key-1")
    with pytest.raises(Conflict):
        confirm_hold(user, other.id, "key-1")
    other.refresh_from_db()
    assert other.status == S.HELD


def test_confirmed_with_different_key_conflicts(user, hold):
    confirm_hold(user, hold.id, "key-1")
    with pytest.raises(Conflict):
        confirm_hold(user, hold.id, "key-2")


def test_confirm_at_exact_expiry_is_gone(user, hold, monkeypatch):
    monkeypatch.setattr("booking.services.timezone.now", lambda: hold.expires_at)
    with pytest.raises(Gone):
        confirm_hold(user, hold.id, "key-1")


def test_confirm_after_expiry_is_gone(user, hold):
    Reservation.objects.filter(pk=hold.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    with pytest.raises(Gone):
        confirm_hold(user, hold.id, "key-1")


def test_confirm_cancelled_hold_is_gone(user, hold):
    cancel_reservation(user, hold.id)
    with pytest.raises(Gone):
        confirm_hold(user, hold.id, "key-1")


def test_other_user_cannot_confirm_or_cancel(make_user, hold):
    stranger = make_user()
    with pytest.raises(NotFound):
        confirm_hold(stranger, hold.id, "key-1")
    with pytest.raises(NotFound):
        cancel_reservation(stranger, hold.id)
    hold.refresh_from_db()
    assert hold.status == S.HELD


def test_unknown_reservation_not_found(user):
    with pytest.raises(NotFound):
        confirm_hold(user, 999999, "key-1")
    with pytest.raises(NotFound):
        cancel_reservation(user, 999999)


def test_cancel_hold_returns_seats(user, event, hold):
    cancel_reservation(user, hold.id)
    assert counts(event)["available"] == 10


def test_cancel_confirmed_returns_seats(user, event, hold):
    confirm_hold(user, hold.id, "key-1")
    cancelled = cancel_reservation(user, hold.id)
    assert cancelled.status == S.CANCELLED
    assert cancelled.cancelled_at is not None
    assert counts(event)["available"] == 10


def test_cancel_twice_is_harmless(user, event, hold):
    cancel_reservation(user, hold.id)
    again = cancel_reservation(user, hold.id)
    assert again.status == S.CANCELLED
    assert counts(event)["available"] == 10


def test_replay_after_cancel_returns_cancelled(user, hold):
    confirm_hold(user, hold.id, "key-1")
    cancel_reservation(user, hold.id)
    replay, created = confirm_hold(user, hold.id, "key-1")
    assert created is False
    assert replay.status == S.CANCELLED  # never re-books


@pytest.mark.parametrize("bad_key", ["", "   ", "x" * 256, None, 123])
def test_blank_or_long_key_rejected(user, hold, bad_key):
    with pytest.raises(InvalidInput):
        confirm_hold(user, hold.id, bad_key)
