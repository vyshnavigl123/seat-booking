"""Check every requirement of the brief against a running deployment, the way a judge would, and print a checklist.

Usage:
    python scripts/acceptance.py --base-url https://seat-booking-xzqi.onrender.com
    python scripts/acceptance.py --base-url https://seat-booking-xzqi.onrender.com --wait-expiry   # also waits out a real 2-minute TTL

Exit code 0 = every check passed. Only standard library.
"""

import argparse
import secrets
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from hammer import call  # same folder

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def section(title):
    print(f"\n{title}")


def race(n, fn):
    barrier = threading.Barrier(n)

    def run(i):
        barrier.wait()
        return fn(i)

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(run, range(n)))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--wait-expiry", action="store_true", help="wait for a real hold TTL to lapse (~2 min)")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    tag = "acc-" + secrets.token_hex(3)

    def api(method, path, body=None, token=None, key=None):
        return call(base, method, path, body, token, {"Idempotency-Key": key} if key else None)

    def signup(name):
        status, body = api("POST", "/api/auth/signup", {"username": f"{tag}-{name}", "password": secrets.token_urlsafe(16)})
        if status != 201:
            sys.exit(f"cannot sign up ({status}): {body}  -- is the app awake? open it in a browser first")
        return body["token"]

    def counts(token, event_id):
        e = api("GET", f"/api/events/{event_id}", token=token)[1]
        return e["held"], e["confirmed"], e["available"]

    print(f"Acceptance checks against {base}")

    section("Accounts")
    password = secrets.token_urlsafe(16)
    status, body = api("POST", "/api/auth/signup", {"username": f"{tag}-judge", "password": password})
    check("sign up returns 201 and a token", status == 201 and body.get("token"), f"{status} {body}")
    status, login = api("POST", "/api/auth/login", {"username": f"{tag}-judge", "password": password})
    check("log in returns the same token", status == 200 and login.get("token") == body.get("token"), f"{status}")
    check("wrong password is refused", api("POST", "/api/auth/login", {"username": f"{tag}-judge", "password": "nope"})[0] == 400)
    check("same username twice is refused", api("POST", "/api/auth/signup", {"username": f"{tag}-judge", "password": password})[0] == 400)
    check("not logged in -> refused (401/403)", api("GET", "/api/events")[0] in (401, 403))
    org, alice, bob = signup("org"), signup("alice"), signup("bob")

    section("Create event")
    status, event = api("POST", "/api/events", {"name": f"{tag} concert", "capacity": 5}, org)
    check("organiser creates an event with a fixed capacity", status == 201 and event.get("capacity") == 5, f"{status} {event}")
    eid = event["id"]
    for bad in (0, -3, "ten", 100001, 10**30):
        check(f"capacity {bad!r} is refused with 400", api("POST", "/api/events", {"name": "x", "capacity": bad}, org)[0] == 400)

    section("Browse")
    status, events = api("GET", "/api/events", token=bob)
    check("another signed-in user sees the event", status == 200 and any(e["id"] == eid for e in events))
    check("availability starts at capacity", counts(bob, eid) == (0, 0, 5))
    check("unknown event -> 404", api("GET", "/api/events/999999999", token=bob)[0] == 404)

    section("Hold (1..N seats, visible TTL)")
    status, h = api("POST", f"/api/events/{eid}/holds", {"seats": 2}, alice)
    check("hold 2 seats -> 201 HELD", status == 201 and h.get("status") == "HELD", f"{status} {h}")
    check("hold shows a TTL (expires_at, seconds_left 1..120)", h.get("expires_at") and 0 < h.get("seconds_left", 0) <= 120)
    check("availability drops live (held=2, available=3)", counts(bob, eid) == (2, 0, 3))
    for bad in (0, -1, 11, 10**30, "2", 1.5, True, None):
        check(f"seats {bad!r} is refused with 400", api("POST", f"/api/events/{eid}/holds", {"seats": bad}, alice)[0] == 400)
    check("more seats than available -> 409", api("POST", f"/api/events/{eid}/holds", {"seats": 4}, bob)[0] == 409)

    section("Confirm (idempotent)")
    check("confirm without Idempotency-Key -> 400", api("POST", f"/api/reservations/{h['id']}/confirm", token=alice)[0] == 400)
    first = api("POST", f"/api/reservations/{h['id']}/confirm", token=alice, key="judge-key-1")
    second = api("POST", f"/api/reservations/{h['id']}/confirm", token=alice, key="judge-key-1")
    check("first confirm -> 201 CONFIRMED", first[0] == 201 and first[1].get("status") == "CONFIRMED", f"{first}")
    check("retry with same key -> 200 and the identical stored result", second[0] == 200 and second[1] == first[1])
    check("still one booking (held=0, confirmed=2, available=3)", counts(bob, eid) == (0, 2, 3))
    status, h2 = api("POST", f"/api/events/{eid}/holds", {"seats": 1}, alice)
    check("same key on a different hold -> 409", api("POST", f"/api/reservations/{h2['id']}/confirm", token=alice, key="judge-key-1")[0] == 409)

    section("Owners only (G4)")
    check("stranger confirms someone's hold -> 404", api("POST", f"/api/reservations/{h2['id']}/confirm", token=bob, key="x")[0] == 404)
    check("stranger cancels someone's booking -> 404", api("POST", f"/api/reservations/{h['id']}/cancel", token=bob)[0] == 404)
    check("organiser cannot cancel an attendee's booking -> 404", api("POST", f"/api/reservations/{h['id']}/cancel", token=org)[0] == 404)
    check("nothing changed (held=1, confirmed=2, available=2)", counts(bob, eid) == (1, 2, 2))

    section("Cancel returns seats")
    check("cancel a hold -> 200 CANCELLED", api("POST", f"/api/reservations/{h2['id']}/cancel", token=alice)[1].get("status") == "CANCELLED")
    check("cancel a confirmed booking -> 200 CANCELLED", api("POST", f"/api/reservations/{h['id']}/cancel", token=alice)[1].get("status") == "CANCELLED")
    check("all 5 seats are back", counts(bob, eid) == (0, 0, 5))

    section("My bookings")
    mine = api("GET", "/api/me/reservations", token=alice)[1]
    check("lists my holds and bookings with status", {r["id"]: r["status"] for r in mine} == {h["id"]: "CANCELLED", h2["id"]: "CANCELLED"})
    check("bob's list does not show alice's reservations", api("GET", "/api/me/reservations", token=bob)[1] == [])

    section("Concurrency (G1, G3, G5)")
    status, race_event = api("POST", "/api/events", {"name": f"{tag} last seats", "capacity": 3}, org)
    racers = [signup(f"racer{i}") for i in range(20)]
    codes = race(20, lambda i: api("POST", f"/api/events/{race_event['id']}/holds", {"seats": 1}, racers[i])[0])
    check("20 people grab 3 seats at once -> exactly 3 win, 17 get 409", codes.count(201) == 3 and codes.count(409) == 17, f"{codes}")
    check("books reconcile after the race (held=3, available=0)", counts(org, race_event["id"]) == (3, 0, 0))
    status, solo = api("POST", "/api/events", {"name": f"{tag} double click", "capacity": 2}, org)
    sh = api("POST", f"/api/events/{solo['id']}/holds", {"seats": 1}, alice)[1]
    results = race(8, lambda i: api("POST", f"/api/reservations/{sh['id']}/confirm", token=alice, key="dbl-click"))
    check("8 simultaneous confirms with one key -> one 201, the rest 200, same booking",
          [r[0] for r in results].count(201) == 1 and {r[1]["id"] for r in results} == {sh["id"]}, f"{[r[0] for r in results]}")
    check("exactly one booking exists (confirmed=1)", counts(org, solo["id"]) == (0, 1, 1))

    section("Expiry (G2)")
    if args.wait_expiry:
        status, exp_event = api("POST", "/api/events", {"name": f"{tag} expiry", "capacity": 1}, org)
        eh = api("POST", f"/api/events/{exp_event['id']}/holds", {"seats": 1}, alice)[1]
        check("event sold out while the hold is live", api("POST", f"/api/events/{exp_event['id']}/holds", {"seats": 1}, bob)[0] == 409)
        wait = eh["seconds_left"] + 3
        print(f"  ...waiting {wait}s for the hold to expire")
        time.sleep(wait)
        check("after the TTL the seat is free again (available=1)", counts(bob, exp_event["id"]) == (0, 0, 1))
        check("someone else can now hold it", api("POST", f"/api/events/{exp_event['id']}/holds", {"seats": 1}, bob)[0] == 201)
        check("confirming the expired hold -> 410", api("POST", f"/api/reservations/{eh['id']}/confirm", token=alice, key="late")[0] == 410)
    else:
        print("  skipped (add --wait-expiry to wait out a real 2-minute hold)")

    passed, total = sum(map(bool, RESULTS)), len(RESULTS)
    print(f"\n{passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
