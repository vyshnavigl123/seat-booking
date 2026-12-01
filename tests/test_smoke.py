from django.db import connection


def test_db_is_postgres(db):
    """The no-oversell lock (SELECT ... FOR UPDATE) needs Postgres, so tests must never run on SQLite."""
    assert connection.vendor == "postgresql"
