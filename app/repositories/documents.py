from dataclasses import dataclass
from datetime import date
from hashlib import sha256

from db.connection import database_connection


@dataclass(frozen=True)
class Document:
    file_id: int
    series_key: str
    sha256: str
    as_of_date: date | None


def save_document(series_key: str, content: bytes) -> tuple[int, str, bool]:
    digest = sha256(content).hexdigest()
    with database_connection() as conn:
        inserted = conn.execute(
            """
            INSERT INTO kic.input_file (series_key, sha256, content)
            VALUES (%s, %s, %s)
            ON CONFLICT (series_key, sha256) DO NOTHING
            RETURNING id
            """,
            (series_key, digest, content),
        ).fetchone()
        if inserted is not None:
            return inserted[0], digest, True

        # A new READ COMMITTED statement sees the competing committed insert.
        existing = conn.execute(
            "SELECT id FROM kic.input_file WHERE series_key = %s AND sha256 = %s",
            (series_key, digest),
        ).fetchone()
        return existing[0], digest, False


def get_document(file_id: int) -> Document | None:
    with database_connection() as conn:
        row = conn.execute(
            "SELECT id, series_key, sha256, as_of_date FROM kic.input_file WHERE id = %s",
            (file_id,),
        ).fetchone()
    return Document(*row) if row is not None else None


def get_document_content(file_id: int) -> bytes | None:
    with database_connection() as conn:
        row = conn.execute(
            "SELECT content FROM kic.input_file WHERE id = %s",
            (file_id,),
        ).fetchone()
    return row[0] if row is not None else None
