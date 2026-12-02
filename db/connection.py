from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from psycopg import Connection


class DatabaseUnavailable(Exception):
    """The database is unconfigured or unreachable."""


class DatabaseOperationFailed(Exception):
    """A database statement or transaction failed."""


@contextmanager
def database_connection() -> Iterator[Connection]:
    database_url = os.environ.get("KIC_DATABASE_URL")
    if not database_url:
        raise DatabaseUnavailable

    try:
        import psycopg
    except ImportError as exc:
        raise DatabaseUnavailable from exc

    try:
        with psycopg.connect(database_url, connect_timeout=5) as conn:
            conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
            yield conn
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable from exc
    except psycopg.Error as exc:
        raise DatabaseOperationFailed from exc
