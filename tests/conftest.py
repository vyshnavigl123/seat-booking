import itertools
from datetime import timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

_counter = itertools.count()


@pytest.fixture
def make_user(db):
    def _make(username=None):
        return User.objects.create_user(username=username or f"user{next(_counter)}", password="pass-12345")
    return _make


@pytest.fixture
def user(make_user):
    return make_user()


@pytest.fixture
def make_event(db, make_user):
    from booking.models import Event

    def _make(capacity=10, name="Test event", organiser=None):
        return Event.objects.create(name=name, capacity=capacity, organiser=organiser or make_user())
    return _make


@pytest.fixture
def in_future():
    return lambda seconds=120: timezone.now() + timedelta(seconds=seconds)


@pytest.fixture
def client_for(make_user):
    """An API client logged in with a token, like a script or a judge would use."""
    from rest_framework.authtoken.models import Token
    from rest_framework.test import APIClient

    def _make(user=None):
        user = user or make_user()
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {Token.objects.get_or_create(user=user)[0].key}")
        client.user = user
        return client
    return _make
