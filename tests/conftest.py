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
