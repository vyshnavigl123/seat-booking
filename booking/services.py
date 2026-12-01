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
from django.db import IntegrityError, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from .errors import Conflict, Gone, InvalidInput, NotEnoughSeats, NotFound, UserSeatLimit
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


def _own_event_id(user, reservation_id):
    """Find which event an owned reservation belongs to (no lock yet). Someone else's id looks like a missing one (G4)."""
    event_id = (
        Reservation.objects.filter(pk=reservation_id, user=user).values_list("event_id", flat=True).first()
    )
    if event_id is None:
        raise NotFound("reservation not found")
    return event_id


def _lock_own_reservation(user, reservation_id):
    """Lock order is always event first, then reservation, so two requests can never deadlock."""
    lock_event(_own_event_id(user, reservation_id))
    return Reservation.objects.select_for_update().get(pk=reservation_id, user=user)


def confirm_hold(user, reservation_id, key):
    """Turn a hold into a booking. Returns (reservation, created).

    G3: the same idempotency key always maps to the same reservation and never creates a second booking.
    """
    if not isinstance(key, str) or not key.strip() or len(key) > 255:
        raise InvalidInput("Idempotency-Key is required (1 to 255 characters)")

    # Replay: this key was already used by this user.
    used = Reservation.objects.filter(user=user, idempotency_key=key).first()
    if used is not None:
        if used.pk != reservation_id:
            raise Conflict("this Idempotency-Key was already used for another reservation")
        return used, False

    with transaction.atomic():
        # Confirm also takes the event lock: otherwise a hold that expires while this confirm is running
        # could be given to someone else by place_hold, and then confirmed here too (oversell).
        reservation = _lock_own_reservation(user, reservation_id)
        now = timezone.now()

        if reservation.status == Status.CONFIRMED:
            if reservation.idempotency_key == key:
                return reservation, False  # a parallel retry with the same key finished first
            raise Conflict("this reservation was already confirmed with a different Idempotency-Key")
        if reservation.status != Status.HELD or reservation.expires_at <= now:
            raise Gone("this hold has expired or was cancelled")

        reservation.status = Status.CONFIRMED
        reservation.confirmed_at = now
        reservation.idempotency_key = key
        try:
            with transaction.atomic():  # savepoint: a unique-key clash must not break the outer transaction
                reservation.save(update_fields=["status", "confirmed_at", "idempotency_key"])
        except IntegrityError:
            raise Conflict("this Idempotency-Key was already used for another reservation")
        return reservation, True


def cancel_reservation(user, reservation_id):
    """Cancel your own hold or booking; its seats go back to the event. Cancelling twice is harmless."""
    with transaction.atomic():
        reservation = _lock_own_reservation(user, reservation_id)
        if reservation.status in (Status.HELD, Status.CONFIRMED):
            reservation.status = Status.CANCELLED
            reservation.cancelled_at = timezone.now()
            reservation.save(update_fields=["status", "cancelled_at"])
        return reservation


def expire_stale_holds(now, user=None, event=None):
    """Mark lapsed HELD rows as EXPIRED. Cosmetic only: seat counts already ignore them (G2 is lazy expiry)."""
    stale = Reservation.objects.filter(status=Status.HELD, expires_at__lte=now)
    if user is not None:
        stale = stale.filter(user=user)
    if event is not None:
        stale = stale.filter(event=event)
    return stale.update(status=Status.EXPIRED)
