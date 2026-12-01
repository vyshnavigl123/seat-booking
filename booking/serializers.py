from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from .models import Event, Reservation
from .services import seat_counts


class EventCreateSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=200, trim_whitespace=True)
    capacity = serializers.IntegerField(min_value=1, max_value=settings.MAX_EVENT_CAPACITY)

    def validate_capacity(self, value):
        # DRF's IntegerField turns JSON `true` into 1; a seat count must be a real number.
        if isinstance(self.initial_data.get("capacity"), bool):
            raise serializers.ValidationError("capacity must be a whole number")
        return value


def event_data(event, now=None):
    return {
        "id": event.id,
        "name": event.name,
        "organiser": event.organiser.username,
        "created_at": event.created_at,
        **seat_counts(event, now or timezone.now()),
    }


def reservation_data(r, now=None):
    now = now or timezone.now()
    status = r.status
    if status == Reservation.Status.HELD and r.expires_at <= now:
        status = Reservation.Status.EXPIRED  # lazy expiry: show the truth even before cleanup runs
    return {
        "id": r.id,
        "event_id": r.event_id,
        "event_name": r.event.name,
        "seats": r.seats,
        "status": status,
        "expires_at": r.expires_at,
        "seconds_left": max(0, int((r.expires_at - now).total_seconds())) if status == "HELD" else 0,
        "idempotency_key": r.idempotency_key,
        "created_at": r.created_at,
        "confirmed_at": r.confirmed_at,
        "cancelled_at": r.cancelled_at,
    }
