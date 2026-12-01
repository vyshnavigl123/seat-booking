"""Signup must never return 500, even when the same username is submitted at the same instant."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from rest_framework.test import APIClient


def race(n, fn):
    barrier = threading.Barrier(n)

    def run(_):
        try:
            barrier.wait()
            return fn()
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(run, range(n)))


@pytest.mark.django_db(transaction=True)
def test_concurrent_api_signup_same_username_never_500():
    body = {"username": "same-name", "password": "a-Strong-pass-9"}
    codes = race(8, lambda: APIClient().post("/api/auth/signup", body, format="json").status_code)
    assert sorted(codes) == [201] + [400] * 7
    assert User.objects.filter(username="same-name").count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_page_signup_same_username_never_500():
    form = {"username": "same-page", "password1": "a-Strong-pass-9", "password2": "a-Strong-pass-9"}
    codes = race(8, lambda: Client().post("/signup/", form).status_code)
    assert 500 not in codes
    assert codes.count(302) == 1  # exactly one account created and logged in
    assert User.objects.filter(username="same-page").count() == 1


@pytest.mark.parametrize("path", ["/api/auth/signup", "/api/auth/login"])
@pytest.mark.parametrize("field", ["username", "password"])
def test_nul_character_rejected_not_500(db, path, field):
    body = {"username": "plain", "password": "a-Strong-pass-9"}
    body[field] = body[field][:2] + "\x00" + body[field][2:]
    r = APIClient().post(path, body, format="json")
    assert r.status_code == 400
    assert "error" in r.json()
