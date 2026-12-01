from django.conf import settings
from django.db import models
from django.db.models import Q


class Event(models.Model):
    name = models.CharField(max_length=200)
    capacity = models.PositiveIntegerField()
    organiser = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="organised_events")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # The database itself refuses impossible capacities, even if a bug skips validation.
            models.CheckConstraint(
                condition=Q(capacity__gte=1) & Q(capacity__lte=100000),
                name="event_capacity_range",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.capacity} seats)"


class ReservationQuerySet(models.QuerySet):
    def active(self, now):
        """Reservations that currently use seats: every CONFIRMED one, and HELD ones whose TTL has not passed.

        `now` must be passed in (Python time read after taking the event lock), never the database's now().
        A hold with expires_at == now is already expired.
        """
        return self.filter(
            Q(status=Reservation.Status.CONFIRMED)
            | Q(status=Reservation.Status.HELD, expires_at__gt=now)
        )


class Reservation(models.Model):
    """One row per hold. Confirming a hold turns the same row into a booking (status change, no new row)."""

    class Status(models.TextChoices):
        HELD = "HELD"
        CONFIRMED = "CONFIRMED"
        CANCELLED = "CANCELLED"
        EXPIRED = "EXPIRED"

    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name="reservations")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reservations")
    seats = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.HELD)
    expires_at = models.DateTimeField()
    idempotency_key = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    objects = ReservationQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(seats__gte=1), name="reservation_seats_positive"),
            # One idempotency key belongs to exactly one reservation per user (G3 last line of defence).
            models.UniqueConstraint(
                fields=["user", "idempotency_key"],
                condition=Q(idempotency_key__isnull=False),
                name="uniq_user_idem_key",
            ),
        ]
        indexes = [models.Index(fields=["event", "status", "expires_at"], name="resv_event_status_exp")]

    def __str__(self):
        return f"#{self.pk} {self.user} x{self.seats} {self.status}"
