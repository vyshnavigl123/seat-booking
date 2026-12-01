"""JSON API. Thin wrappers: all seat rules live in services.py."""

from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from . import services
from .errors import BookingError, InvalidInput
from .models import Event, Reservation
from .serializers import EventCreateSerializer, event_data, reservation_data


def exception_handler(exc, context):
    """Every error the API returns has the same shape: {"error": "<message>"}."""
    if isinstance(exc, BookingError):
        return Response({"error": exc.message}, status=exc.status)
    response = drf_exception_handler(exc, context)
    if response is not None:
        response.data = {"error": _first_message(response.data)}
    return response


def _first_message(data):
    if isinstance(data, dict):
        if "detail" in data:
            return str(data["detail"])
        field, value = next(iter(data.items()))
        return f"{field}: {_first_message(value)}"
    if isinstance(data, list) and data:
        return _first_message(data[0])
    return str(data)


@api_view(["GET", "POST"])
def events(request):
    if request.method == "GET":
        return Response([event_data(e) for e in Event.objects.select_related("organiser")])
    serializer = EventCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    event = Event.objects.create(organiser=request.user, **serializer.validated_data)
    return Response(event_data(event), status=status.HTTP_201_CREATED)


@api_view(["GET"])
def event_detail(request, event_id):
    event = Event.objects.select_related("organiser").filter(pk=event_id).first()
    if event is None:
        return Response({"error": "event not found"}, status=status.HTTP_404_NOT_FOUND)
    return Response(event_data(event))


@api_view(["POST"])
def create_hold(request, event_id):
    if not isinstance(request.data, dict):
        raise InvalidInput("send a JSON object like {\"seats\": 2}")
    hold = services.place_hold(request.user, event_id, request.data.get("seats"))
    return Response(reservation_data(hold), status=status.HTTP_201_CREATED)


@api_view(["POST"])
def confirm(request, reservation_id):
    booking, created = services.confirm_hold(
        request.user, reservation_id, request.headers.get("Idempotency-Key")
    )
    return Response(reservation_data(booking), status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@api_view(["POST"])
def cancel(request, reservation_id):
    return Response(reservation_data(services.cancel_reservation(request.user, reservation_id)))


@api_view(["GET"])
def my_reservations(request):
    mine = Reservation.objects.filter(user=request.user).select_related("event")
    return Response([reservation_data(r) for r in mine])
