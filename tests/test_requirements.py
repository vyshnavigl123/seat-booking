"""One test (or more) per line of the challenge brief, through the HTTP API, the way a judge would use it.

Brief: https://hackathon.snovasys.com/event/4 . Each test name starts with the requirement it proves.
"""
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from booking.models import Reservation


@pytest.fixture
def organiser(client_for):
    return client_for()


@pytest.fixture
def alice(client_for):
    return client_for()


@pytest.fixture
def bob(client_for):
    return client_for()


def new_event(client, capacity=5, name="Workshop"):
    r = client.post("/api/events", {"name": name, "capacity": capacity}, format="json")
    assert r.status_code == 201, r.json()
    return r.json()


def hold(client, event_id, seats):
    return client.post(f"/api/events/{event_id}/holds", {"seats": seats}, format="json")


def confirm(client, reservation_id, key):
    return client.post(f"/api/reservations/{reservation_id}/confirm", HTTP_IDEMPOTENCY_KEY=key)


def cancel(client, reservation_id):
    return client.post(f"/api/reservations/{reservation_id}/cancel")


def counts(client, event_id):
    e = client.get(f"/api/events/{event_id}").json()
    return e["held"], e["confirmed"], e["available"]


def lapse(reservation_id):
    """Make a hold's TTL pass without waiting 2 minutes."""
    Reservation.objects.filter(pk=reservation_id).update(expires_at=timezone.now() - timedelta(seconds=1))


# ---- Accounts: sign up and log in ----

def test_accounts_signup_then_login_gives_working_token(db):
    anon = APIClient()
    token = anon.post("/api/auth/signup", {"username": "judge", "password": "a-Strong-pass-9"}, format="json").json()["token"]
    login = anon.post("/api/auth/login", {"username": "judge", "password": "a-Strong-pass-9"}, format="json")
    assert login.status_code == 200 and login.json()["token"] == token
    anon.credentials(HTTP_AUTHORIZATION=f"Token {token}")
    assert anon.get("/api/events").status_code == 200


def test_accounts_bad_token_is_refused(db):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION="Token not-a-real-token")
    assert c.get("/api/events").status_code in (401, 403)


# ---- Create an event: organiser, name, fixed capacity ----

def test_create_event_records_organiser_and_capacity(organiser):
    e = new_event(organiser, capacity=40, name="Bus to Goa")
    assert (e["name"], e["capacity"], e["organiser"]) == ("Bus to Goa", 40, organiser.user.username)
    assert (e["held"], e["confirmed"], e["available"]) == (0, 0, 40)


@pytest.mark.parametrize("capacity", [10**30, -(10**30), 2.5, "1e3", [], {}])
def test_create_event_overflow_and_garbage_capacity_400(organiser, capacity):
    r = organiser.post("/api/events", {"name": "X", "capacity": capacity}, format="json")
    assert r.status_code == 400 and "error" in r.json()


def test_create_event_name_too_long_400(organiser):
    assert organiser.post("/api/events", {"name": "x" * 201, "capacity": 5}, format="json").status_code == 400


# ---- Browse: anyone signed in sees events and live availability ----

def test_browse_other_users_see_live_availability(organiser, alice, bob):
    e = new_event(organiser, capacity=5)
    hold(alice, e["id"], 2)
    listed = {x["id"]: x for x in bob.get("/api/events").json()}
    assert (listed[e["id"]]["held"], listed[e["id"]]["available"]) == (2, 3)


def test_browse_unknown_event_404(alice):
    r = alice.get("/api/events/999999")
    assert r.status_code == 404 and "error" in r.json()


# ---- Hold: 1 to N seats, short-lived, visible TTL ----

def test_hold_shows_visible_ttl(organiser, alice):
    e = new_event(organiser)
    r = hold(alice, e["id"], 3).json()
    assert r["status"] == "HELD" and r["seats"] == 3
    assert 110 <= r["seconds_left"] <= 120
    assert r["expires_at"]


@pytest.mark.parametrize("seats", [10**30, -(10**30), 0, 11, 1.0, "1", None, [], {"n": 1}])
def test_hold_overflow_zero_negative_garbage_400(organiser, alice, seats):
    e = new_event(organiser)
    assert hold(alice, e["id"], seats).status_code == 400
    assert counts(alice, e["id"]) == (0, 0, 5)


def test_hold_form_encoded_or_non_json_body_is_400_not_500(organiser, alice):
    e = new_event(organiser)
    url = f"/api/events/{e['id']}/holds"
    assert alice.post(url, {"seats": "2"}).status_code == 400                       # form-encoded string
    assert alice.post(url, "not json", content_type="application/json").status_code == 400
    assert alice.post(url, "[1, 2]", content_type="application/json").status_code == 400


def test_hold_exactly_all_remaining_seats_then_zero_left(organiser, alice, bob):
    e = new_event(organiser, capacity=4)
    assert hold(alice, e["id"], 4).status_code == 201
    r = hold(bob, e["id"], 1)
    assert r.status_code == 409 and "error" in r.json()


# ---- Confirm: idempotent with a client key ----

def test_confirm_retry_returns_identical_stored_result(organiser, alice):
    e = new_event(organiser)
    h = hold(alice, e["id"], 2).json()
    first, second, third = (confirm(alice, h["id"], "retry-key") for _ in range(3))
    assert [first.status_code, second.status_code, third.status_code] == [201, 200, 200]
    assert first.json() == second.json() == third.json()
    assert counts(alice, e["id"]) == (0, 2, 3)


def test_confirm_same_key_used_by_two_different_users_is_independent(organiser, alice, bob):
    """Keys belong to one user: two people who happen to pick the same key both get their own booking."""
    e = new_event(organiser)
    ha, hb = hold(alice, e["id"], 1).json(), hold(bob, e["id"], 1).json()
    assert confirm(alice, ha["id"], "shared-key").status_code == 201
    assert confirm(bob, hb["id"], "shared-key").status_code == 201
    assert counts(alice, e["id"]) == (0, 2, 3)


def test_confirm_expired_hold_is_410_and_seats_already_free(organiser, alice):
    e = new_event(organiser, capacity=2)
    h = hold(alice, e["id"], 2).json()
    lapse(h["id"])
    assert confirm(alice, h["id"], "late").status_code == 410
    assert counts(alice, e["id"]) == (0, 0, 2)


def test_confirm_unknown_or_huge_id_404_not_500(alice):
    assert confirm(alice, 999999, "k").status_code == 404
    assert confirm(alice, 2**63, "k").status_code == 404
    assert cancel(alice, 2**63).status_code == 404


# ---- Cancel / expire: seats go back to inventory ----

def test_expired_hold_seats_rebookable_by_someone_else(organiser, alice, bob):
    e = new_event(organiser, capacity=3)
    h = hold(alice, e["id"], 3).json()
    assert hold(bob, e["id"], 1).status_code == 409   # sold out while the hold is live
    lapse(h["id"])
    assert hold(bob, e["id"], 3).status_code == 201   # G2: seats came back by themselves
    assert counts(bob, e["id"]) == (3, 0, 0)


def test_cancel_hold_and_cancel_booking_both_return_seats(organiser, alice):
    e = new_event(organiser, capacity=5)
    h1, h2 = hold(alice, e["id"], 2).json(), hold(alice, e["id"], 3).json()
    confirm(alice, h2["id"], "k2")
    assert counts(alice, e["id"]) == (2, 3, 0)
    assert cancel(alice, h1["id"]).json()["status"] == "CANCELLED"
    assert cancel(alice, h2["id"]).json()["status"] == "CANCELLED"
    assert counts(alice, e["id"]) == (0, 0, 5)


# ---- My bookings: own holds AND bookings only ----

def test_my_bookings_lists_holds_and_bookings_with_status(organiser, alice, bob):
    e = new_event(organiser, capacity=10)
    held = hold(alice, e["id"], 1).json()
    booked = hold(alice, e["id"], 2).json()
    confirm(alice, booked["id"], "k")
    expired = hold(alice, e["id"], 1).json()
    lapse(expired["id"])
    hold(bob, e["id"], 1)  # must not appear

    mine = {r["id"]: r["status"] for r in alice.get("/api/me/reservations").json()}
    assert mine == {held["id"]: "HELD", booked["id"]: "CONFIRMED", expired["id"]: "EXPIRED"}


# ---- G4: owners only, server-side, for holds AND confirmed bookings ----

def test_g4_stranger_cannot_cancel_a_confirmed_booking(organiser, alice, bob):
    e = new_event(organiser, capacity=3)
    h = hold(alice, e["id"], 2).json()
    confirm(alice, h["id"], "k")
    assert cancel(bob, h["id"]).status_code == 404
    assert confirm(bob, h["id"], "k").status_code == 404   # even with the owner's own key
    assert counts(alice, e["id"]) == (0, 2, 1)


def test_g4_organiser_cannot_cancel_attendees_booking(organiser, alice):
    e = new_event(organiser, capacity=3)
    h = hold(alice, e["id"], 1).json()
    assert cancel(organiser, h["id"]).status_code == 404


# ---- G5: the books reconcile after a long mixed sequence ----

def test_g5_books_reconcile_after_mixed_operations(organiser, alice, bob, client_for):
    e = new_event(organiser, capacity=20)
    carol = client_for()
    a1 = hold(alice, e["id"], 3).json()
    a2 = hold(alice, e["id"], 2).json()
    b1 = hold(bob, e["id"], 4).json()
    c1 = hold(carol, e["id"], 5).json()
    confirm(alice, a1["id"], "a1")
    confirm(bob, b1["id"], "b1")
    cancel(bob, b1["id"])            # confirmed then cancelled
    lapse(c1["id"])                  # expired
    cancel(alice, a2["id"])          # held then cancelled
    hold(carol, e["id"], 6)          # new hold reusing freed seats

    held, confirmed, available = counts(alice, e["id"])
    assert (held, confirmed) == (6, 3)
    assert available == 20 - held - confirmed == 11
