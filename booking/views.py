"""HTML pages. Like the API, they only call services.py, so the seat rules exist in one place."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from . import services
from .errors import BookingError
from .models import Event, Reservation
from .serializers import EventCreateSerializer, event_data, reservation_data


def _to_int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None  # validate_seats will reject it with a clear message


@login_required
def event_list(request):
    if request.method == "POST":
        form = EventCreateSerializer(data={"name": request.POST.get("name"), "capacity": request.POST.get("capacity")})
        if form.is_valid():
            Event.objects.create(organiser=request.user, **form.validated_data)
            messages.success(request, "Event created.")
        else:
            for field, errors in form.errors.items():
                messages.error(request, f"{field}: {errors[0]}")
        return redirect("event_list")
    now = timezone.now()
    events = [event_data(e, now) for e in Event.objects.select_related("organiser")]
    return render(request, "booking/event_list.html", {"events": events})


@login_required
def event_detail(request, event_id):
    event = get_object_or_404(Event.objects.select_related("organiser"), pk=event_id)
    if request.method == "POST":
        try:
            services.place_hold(request.user, event.id, _to_int(request.POST.get("seats")))
        except BookingError as exc:
            messages.error(request, exc.message)
            return redirect("event_detail", event_id=event.id)
        messages.success(request, "Seats held. Confirm before the timer runs out.")
        return redirect("my_bookings")
    services.expire_stale_holds(timezone.now(), event=event)
    return render(request, "booking/event_detail.html", {"event": event_data(event)})


@login_required
def my_bookings(request):
    now = timezone.now()
    services.expire_stale_holds(now, user=request.user)
    mine = Reservation.objects.filter(user=request.user).select_related("event")
    return render(request, "booking/my_bookings.html", {"reservations": [reservation_data(r, now) for r in mine]})
