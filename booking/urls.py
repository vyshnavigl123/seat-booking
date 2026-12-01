from django.urls import path

from . import api

urlpatterns = [
    path("events", api.events),
    path("events/<int:event_id>", api.event_detail),
    path("events/<int:event_id>/holds", api.create_hold),
    path("reservations/<int:reservation_id>/confirm", api.confirm),
    path("reservations/<int:reservation_id>/cancel", api.cancel),
    path("me/reservations", api.my_reservations),
]
