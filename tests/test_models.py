from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from booking.models import Event, Reservation

S = Reservation.Status


def test_capacity_zero_rejected_by_db(user):
    with pytest.raises(IntegrityError):
        Event.objects.create(name="Zero", capacity=0, organiser=user)


def test_capacity_over_max_rejected_by_db(user):
    with pytest.raises(IntegrityError):
        Event.objects.create(name="Huge", capacity=100001, organiser=user)


def test_seats_zero_rejected_by_db(user, make_event, in_future):
    event = make_event()
    with pytest.raises(IntegrityError):
        Reservation.objects.create(event=event, user=user, seats=0, status=S.HELD, expires_at=in_future())


def test_same_user_same_key_twice_rejected(user, make_event, in_future):
    event = make_event()
    common = dict(event=event, user=user, seats=1, status=S.CONFIRMED, expires_at=in_future())
    Reservation.objects.create(idempotency_key="abc", **common)
    with pytest.raises(IntegrityError), transaction.atomic():
        Reservation.objects.create(idempotency_key="abc", **common)
    # Many reservations without a key are fine (the unique rule only applies to non-null keys).
    Reservation.objects.create(idempotency_key=None, **common)
    Reservation.objects.create(idempotency_key=None, **common)


def test_active_excludes_expired_and_cancelled(user, make_event):
    event = make_event()
    now = timezone.now()

    def make(status, expires_at):
        return Reservation.objects.create(event=event, user=user, seats=1, status=status, expires_at=expires_at)

    confirmed = make(S.CONFIRMED, now - timedelta(seconds=500))  # confirmed never expires
    held_future = make(S.HELD, now + timedelta(seconds=60))
    make(S.HELD, now - timedelta(seconds=1))                     # TTL lapsed
    make(S.HELD, now)                                            # exactly at expiry -> not active
    make(S.CANCELLED, now + timedelta(seconds=60))

    assert set(Reservation.objects.active(now)) == {confirmed, held_future}
