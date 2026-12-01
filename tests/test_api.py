import pytest
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from booking.models import Event, Reservation


@pytest.fixture
def client_for(make_user):
    """An API client logged in with a token, like a script or a judge would use."""
    def _make(user=None):
        user = user or make_user()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=user)[0].key}")
        client.user = user
        return client
    return _make


@pytest.fixture
def api(client_for):
    return client_for()


def create_event(api, capacity=10, name="Concert"):
    return api.post("/api/events", {"name": name, "capacity": capacity}, format="json")


def test_signup_login_flow(db):
    anon = APIClient()
    r = anon.post("/api/auth/signup", {"username": "vyshnavi", "password": "a-Strong-pass-9"}, format="json")
    assert r.status_code == 201
    assert r.json()["username"] == "vyshnavi" and r.json()["token"]

    dup = anon.post("/api/auth/signup", {"username": "vyshnavi", "password": "a-Strong-pass-9"}, format="json")
    assert dup.status_code == 400 and "error" in dup.json()

    weak = anon.post("/api/auth/signup", {"username": "other", "password": "123"}, format="json")
    assert weak.status_code == 400

    ok = anon.post("/api/auth/login", {"username": "vyshnavi", "password": "a-Strong-pass-9"}, format="json")
    assert ok.status_code == 200 and ok.json()["token"] == r.json()["token"]

    bad = anon.post("/api/auth/login", {"username": "vyshnavi", "password": "wrong"}, format="json")
    assert bad.status_code == 400 and "error" in bad.json()


@pytest.mark.parametrize("capacity", [0, -5, "ten", 100001, None, True])
def test_create_event_validation(api, capacity):
    r = create_event(api, capacity=capacity)
    assert r.status_code == 400
    assert "error" in r.json()
    assert Event.objects.count() == 0


def test_create_event_blank_name_rejected(api):
    assert create_event(api, name="   ").status_code == 400


def test_full_flow_hold_confirm_cancel(api):
    event = create_event(api, capacity=5).json()
    assert event["available"] == 5 and event["organiser"] == api.user.username

    hold = api.post(f"/api/events/{event['id']}/holds", {"seats": 2}, format="json")
    assert hold.status_code == 201
    body = hold.json()
    assert body["status"] == "HELD" and 0 < body["seconds_left"] <= 120
    assert api.get(f"/api/events/{event['id']}").json()["available"] == 3

    confirm = api.post(f"/api/reservations/{body['id']}/confirm", HTTP_IDEMPOTENCY_KEY="k1")
    assert confirm.status_code == 201 and confirm.json()["status"] == "CONFIRMED"
    counts = api.get(f"/api/events/{event['id']}").json()
    assert (counts["held"], counts["confirmed"], counts["available"]) == (0, 2, 3)

    cancel = api.post(f"/api/reservations/{body['id']}/cancel")
    assert cancel.status_code == 200 and cancel.json()["status"] == "CANCELLED"
    assert api.get(f"/api/events/{event['id']}").json()["available"] == 5


def test_hold_errors(api):
    event = create_event(api, capacity=2).json()
    url = f"/api/events/{event['id']}/holds"
    assert api.post(url, {"seats": "2"}, format="json").status_code == 400
    assert api.post(url, {"seats": True}, format="json").status_code == 400
    assert api.post(url, {}, format="json").status_code == 400
    assert api.post(url, {"seats": 3}, format="json").status_code == 409
    assert api.post("/api/events/999999/holds", {"seats": 1}, format="json").status_code == 404


def test_confirm_replay_returns_200_same_body(api):
    event = create_event(api).json()
    hold = api.post(f"/api/events/{event['id']}/holds", {"seats": 1}, format="json").json()
    url = f"/api/reservations/{hold['id']}/confirm"
    first = api.post(url, HTTP_IDEMPOTENCY_KEY="k1")
    again = api.post(url, HTTP_IDEMPOTENCY_KEY="k1")
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json() == again.json()
    assert Reservation.objects.filter(status="CONFIRMED").count() == 1


def test_confirm_without_key_400(api):
    event = create_event(api).json()
    hold = api.post(f"/api/events/{event['id']}/holds", {"seats": 1}, format="json").json()
    assert api.post(f"/api/reservations/{hold['id']}/confirm").status_code == 400


def test_long_idempotency_key_400(api):
    event = create_event(api).json()
    hold = api.post(f"/api/events/{event['id']}/holds", {"seats": 1}, format="json").json()
    r = api.post(f"/api/reservations/{hold['id']}/confirm", HTTP_IDEMPOTENCY_KEY="x" * 256)
    assert r.status_code == 400


def test_other_users_reservation_404(client_for):
    owner, stranger = client_for(), client_for()
    event = create_event(owner).json()
    hold = owner.post(f"/api/events/{event['id']}/holds", {"seats": 1}, format="json").json()

    assert stranger.post(f"/api/reservations/{hold['id']}/confirm", HTTP_IDEMPOTENCY_KEY="k").status_code == 404
    assert stranger.post(f"/api/reservations/{hold['id']}/cancel").status_code == 404
    assert Reservation.objects.get(pk=hold["id"]).status == "HELD"


def test_me_reservations_only_mine(client_for):
    me, other = client_for(), client_for()
    event = create_event(me).json()
    mine = me.post(f"/api/events/{event['id']}/holds", {"seats": 1}, format="json").json()
    other.post(f"/api/events/{event['id']}/holds", {"seats": 1}, format="json")

    listed = me.get("/api/me/reservations").json()
    assert [r["id"] for r in listed] == [mine["id"]]
    assert listed[0]["event_name"] == "Concert"


def test_events_list_shows_counts(api):
    create_event(api, capacity=3, name="A")
    events = api.get("/api/events").json()
    assert events[0]["name"] == "A" and events[0]["available"] == 3


@pytest.mark.parametrize(
    "method,url",
    [
        ("get", "/api/events"),
        ("post", "/api/events"),
        ("get", "/api/events/1"),
        ("post", "/api/events/1/holds"),
        ("post", "/api/reservations/1/confirm"),
        ("post", "/api/reservations/1/cancel"),
        ("get", "/api/me/reservations"),
    ],
)
def test_unauthenticated_gets_401_or_403(db, method, url):
    r = getattr(APIClient(), method)(url)
    assert r.status_code in (401, 403)
