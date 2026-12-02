"""Fire many hold requests at one event at the same instant, then check that nothing was oversold.

Usage:
    python scripts/hammer.py --base-url http://127.0.0.1:8000
    python scripts/hammer.py --base-url https://<your-app>.onrender.com --users 50 --capacity 10

Exit code 0 = no oversell and the books reconcile, 1 = a guarantee was broken.
Only standard library, so it runs anywhere with Python 3.
"""

import argparse
import json
import secrets
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor


def call(base, method, path, body=None, token=None, headers=None):
    request = urllib.request.Request(base + path, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Token {token}")
    for name, value in (headers or {}).items():
        request.add_header(name, value)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(request, data=data, timeout=60) as response:
            return response.status, _json(response.read())
    except urllib.error.HTTPError as error:
        return error.code, _json(error.read())
    except (urllib.error.URLError, ConnectionError, TimeoutError) as error:
        return "conn-error", {"error": str(error)}  # counted, not crashed: the server never answered


def _json(raw):
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {"error": "non-JSON response: " + raw[:120].decode(errors="replace")}  # e.g. an HTML 500 page


def signup(base, prefix, i):
    status, body = call(base, "POST", "/api/auth/signup", {"username": f"{prefix}-{i}", "password": secrets.token_urlsafe(16)})
    if status != 201:
        sys.exit(f"signup failed ({status}): {body}")
    return body["token"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--users", type=int, default=50)
    parser.add_argument("--capacity", type=int, default=10)
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    prefix = "hammer-" + secrets.token_hex(3)

    print(f"signing up {args.users} users...")
    with ThreadPoolExecutor(max_workers=10) as pool:
        tokens = list(pool.map(lambda i: signup(base, prefix, i), range(args.users + 1)))
    organiser, buyers = tokens[0], tokens[1:]

    status, event = call(base, "POST", "/api/events", {"name": f"Hammer {prefix}", "capacity": args.capacity}, organiser)
    if status != 201:
        sys.exit(f"create event failed ({status}): {event}")

    print(f"firing {args.users} simultaneous holds of 1 seat at event {event['id']} (capacity {args.capacity})...")
    barrier = threading.Barrier(args.users)

    def hold(token):
        barrier.wait()
        return call(base, "POST", f"/api/events/{event['id']}/holds", {"seats": 1}, token)[0]

    with ThreadPoolExecutor(max_workers=args.users) as pool:
        codes = list(pool.map(hold, buyers))

    successes = codes.count(201)
    _, counts = call(base, "GET", f"/api/events/{event['id']}", token=organiser)
    print(f"status codes: { {c: codes.count(c) for c in sorted(set(codes), key=str)} }")
    print(f"successes={successes} capacity={args.capacity} held={counts['held']} "
          f"confirmed={counts['confirmed']} available={counts['available']}")

    oversold = successes > args.capacity
    reconciles = counts["available"] == counts["capacity"] - counts["held"] - counts["confirmed"] and counts["held"] == successes
    if oversold or not reconciles:
        print("FAIL: oversold" if oversold else "FAIL: counts do not reconcile")
        return 1
    print("PASS: no oversell, books reconcile")
    return 0


if __name__ == "__main__":
    sys.exit(main())
