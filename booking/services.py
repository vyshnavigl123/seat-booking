"""All seat logic lives here. The API and the HTML pages only call these functions.

The no-oversell rule (G1):
  every change to who owns seats first locks the event row with SELECT ... FOR UPDATE.
  While we hold that lock, no other request can hold, confirm or cancel seats on the same event,
  so "count the seats in use, then insert if enough are free" cannot be interleaved.

Clock rule: `now` is Python's timezone.now(), read AFTER the lock is acquired.
  Postgres now() is the transaction start time, which would be stale if we waited for the lock.
"""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from .errors import InvalidInput, NotEnoughSeats, NotFound, UserSeatLimit
from .models import Event, Reservation

Status = Reservation.Status


def seat_counts(event, now):
    """G5: one query, one source of truth. available = capacity - held - confirmed."""
    totals = Reservation.objects.filter(event=event).aggregate(
        held=Sum("seats", filter=Q(status=Status.HELD, expires_at__gt=now), default=0),
        confirmed=Sum("seats", filter=Q(status=Status.CONFIRMED), default=0),
    )
    return {
        "capacity": event.capacity,
        "held": totals["held"],
        "confirmed": totals["confirmed"],
        "available": event.capacity - totals["held"] - totals["confirmed"],
    }


def validate_seats(value):
    # `type(value) is int` on purpose: isinstance(True, int) is True in Python, so a JSON `true` would sneak in as 1.
    if type(value) is not int or not 1 <= value <= settings.MAX_SEATS_PER_HOLD:
        raise InvalidInput(f"seats must be a whole number from 1 to {settings.MAX_SEATS_PER_HOLD}")
    return value


def lock_event(event_id):
    """Take the event row lock (released when the surrounding transaction ends)."""
    try:
        return Event.objects.select_for_update().get(pk=event_id)
    except Event.DoesNotExist:
        raise NotFound("event not found")


def place_hold(user, event_id, seats):
    seats = validate_seats(seats)
    with transaction.atomic():
        event = lock_event(event_id)
        now = timezone.now()  # read after the lock, see module docstring

        if seats > seat_counts(event, now)["available"]:
            raise NotEnoughSeats("not enough seats available")

        mine = Reservation.objects.active(now).filter(event=event, user=user).aggregate(n=Sum("seats", default=0))["n"]
        if mine + seats > settings.MAX_SEATS_PER_USER_PER_EVENT:
            raise UserSeatLimit(
                f"you can have at most {settings.MAX_SEATS_PER_USER_PER_EVENT} seats on one event (you have {mine})"
            )

        return Reservation.objects.create(
            event=event,
            user=user,
            seats=seats,
            status=Status.HELD,
            expires_at=now + timedelta(seconds=settings.HOLD_TTL_SECONDS),
        )
