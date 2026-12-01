from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from booking.models import Event, Reservation
from booking.services import place_hold, seat_counts


@pytest.fixture
def browser(user):
    c = Client()
    c.force_login(user)
    return c


@pytest.mark.parametrize("url", ["/", "/events/1/", "/me/"])
def test_pages_require_login(db, url):
    r = Client().get(url)
    assert r.status_code == 302 and r.url.startswith("/login/")


def test_signup_page_creates_user_and_logs_in(db):
    c = Client()
    r = c.post("/signup/", {"username": "vy", "password1": "a-Strong-pass-9", "password2": "a-Strong-pass-9"})
    assert r.status_code == 302
    assert User.objects.filter(username="vy").exists()
    assert c.get("/").status_code == 200  # now logged in


def test_login_page_renders(db):
    assert Client().get("/login/").status_code == 200


def test_event_list_shows_available(browser, make_event):
    make_event(capacity=7, name="Bus to Goa")
    page = browser.get("/").content.decode()
    assert "Bus to Goa" in page
    assert "7 of 7" in page


def test_create_event_via_form(browser, user):
    r = browser.post("/", {"name": "Workshop", "capacity": "25"})
    assert r.status_code == 302
    assert Event.objects.get(name="Workshop").organiser == user


def test_create_event_via_form_rejects_bad_capacity(browser):
    r = browser.post("/", {"name": "Bad", "capacity": "0"}, follow=True)
    assert Event.objects.count() == 0
    assert "capacity" in r.content.decode()


def test_hold_via_form_then_listed_on_me(browser, make_event):
    event = make_event(capacity=5)
    r = browser.post(f"/events/{event.id}/", {"seats": "2"})
    assert r.status_code == 302 and r.url == "/me/"
    page = browser.get("/me/").content.decode()
    hold = Reservation.objects.get()
    assert f'data-expires-at="{hold.expires_at.isoformat()}"' in page
    assert "HELD" in page


def test_hold_form_error_is_shown(browser, make_event):
    event = make_event(capacity=1)
    r = browser.post(f"/events/{event.id}/", {"seats": "5"}, follow=True)
    assert "seats" in r.content.decode()
    assert Reservation.objects.count() == 0


def test_event_detail_unknown_is_404(browser):
    assert browser.get("/events/999999/").status_code == 404


def test_expire_command_marks_expired(user, make_event):
    event = make_event(capacity=3)
    hold = place_hold(user, event.id, 2)
    Reservation.objects.filter(pk=hold.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    before = seat_counts(event, timezone.now())

    call_command("expire_holds")

    hold.refresh_from_db()
    assert hold.status == Reservation.Status.EXPIRED
    assert seat_counts(event, timezone.now()) == before  # cleanup is cosmetic; counts were already right
