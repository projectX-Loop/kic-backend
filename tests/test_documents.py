import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from hashlib import sha256
from importlib.resources import files
from io import BytesIO
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.main import app
from app.routers.documents import MAX_PDF_SIZE
from db.connection import database_connection


@pytest.fixture
def synthetic_pdf() -> bytes:
    output = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(output)
    return output.getvalue()


@pytest.fixture(scope="module")
def database_url():
    url = os.environ.get("KIC_TEST_DATABASE_URL")
    if not url:
        pytest.skip("KIC_TEST_DATABASE_URL must identify a dedicated empty test database")
    psycopg = pytest.importorskip("psycopg")
    sql = files("db").joinpath("001_documents.sql").read_text(encoding="utf-8")
    with psycopg.connect(url) as conn:
        if conn.execute("SELECT to_regnamespace('kic')").fetchone()[0] is not None:
            pytest.fail("KIC_TEST_DATABASE_URL already has a kic schema")
        conn.execute(sql)

    try:
        yield url
    finally:
        with psycopg.connect(url) as conn:
            conn.execute("DROP SCHEMA kic CASCADE")


@pytest.fixture
def configured_db(database_url, monkeypatch):
    monkeypatch.setenv("KIC_DATABASE_URL", database_url)


def test_upload_input_errors_and_missing_database(synthetic_pdf, monkeypatch):
    monkeypatch.delenv("KIC_DATABASE_URL", raising=False)
    path = "/api/v1/documents"
    with TestClient(app) as client:
        missing = client.post(path, files={"file": ("synthetic.pdf", synthetic_pdf)})
        malformed = client.post(path, content=b"bad", headers={"Content-Type": "multipart/form-data"})
        whitespace = client.post(
            path, data={"series_key": " \t "}, files={"file": ("synthetic.pdf", synthetic_pdf)}
        )
        long_key = client.post(
            path, data={"series_key": "a" * 129}, files={"file": ("synthetic.pdf", synthetic_pdf)}
        )
        invalid = client.post(
            path, data={"series_key": "synthetic"}, files={"file": ("synthetic.pdf", b"%PDF-1.7\nbroken")}
        )
        oversized = client.post(
            path,
            data={"series_key": "synthetic"},
            files={"file": ("synthetic.pdf", b"x" * (MAX_PDF_SIZE + 1))},
        )
        invalid_id = client.get(path + "/9223372036854775808")
        unavailable = client.post(
            path, data={"series_key": "synthetic"}, files={"file": ("synthetic.pdf", synthetic_pdf)}
        )
        health = client.get("/health")
        openapi = client.get("/openapi.json").json()

    for response, status, code in (
        (missing, 422, "INVALID_REQUEST"),
        (malformed, 400, "INVALID_REQUEST"),
        (whitespace, 422, "INVALID_REQUEST"),
        (long_key, 422, "INVALID_REQUEST"),
        (invalid, 422, "INVALID_PDF"),
        (oversized, 413, "FILE_TOO_LARGE"),
        (invalid_id, 422, "INVALID_REQUEST"),
        (unavailable, 503, "DATABASE_UNAVAILABLE"),
    ):
        assert response.status_code == status
        assert set(response.json()) == {"code", "message"}
        assert response.json()["code"] == code

    assert health.json() == {"status": "ok"}
    response_types = openapi["paths"][path + "/{file_id}/content"]["get"]["responses"]["200"]["content"]
    assert response_types["application/pdf"]["schema"]["format"] == "binary"


def test_concurrent_intake_returns_one_edition_and_preserves_original(configured_db, synthetic_pdf):
    path = "/api/v1/documents"
    barrier = Barrier(2)

    def upload():
        with TestClient(app) as client:
            barrier.wait(timeout=10)
            return client.post(
                path,
                data={"series_key": "  synthetic-operf  "},
                files={"file": ("synthetic.pdf", synthetic_pdf, "application/octet-stream")},
            )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: upload(), range(2)))

    assert sorted(response.status_code for response in responses) == [200, 201]
    receipt = responses[0].json()
    assert receipt == responses[1].json()
    assert receipt["sha256"] == sha256(synthetic_pdf).hexdigest()
    assert type(receipt["file_id"]) is str

    file_path = f"{path}/{receipt['file_id']}"
    with TestClient(app) as client:
        metadata = client.get(file_path)
        content = client.get(file_path + "/content")
        another = client.post(
            path, data={"series_key": "synthetic-another"}, files={"file": ("synthetic.pdf", synthetic_pdf)}
        )
        missing = client.get(path + "/9223372036854775807")
        missing_content = client.get(path + "/9223372036854775807/content")

    assert metadata.status_code == 200
    assert metadata.json() == {**receipt, "series_key": "synthetic-operf", "as_of_date": None}
    assert content.status_code == 200
    assert content.headers["content-type"] == "application/pdf"
    assert content.content == synthetic_pdf
    assert sha256(content.content).hexdigest() == receipt["sha256"]
    assert another.status_code == 201
    assert another.json()["file_id"] != receipt["file_id"]
    assert another.json()["sha256"] == receipt["sha256"]
    for response in (missing, missing_content):
        assert response.status_code == 404
        assert response.json()["code"] == "RESOURCE_NOT_FOUND"

    with database_connection() as conn:
        assert conn.execute(
            "SELECT count(*) FROM kic.input_file WHERE series_key = 'synthetic-operf'"
        ).fetchone()[0] == 1


def test_migration_enforces_edition_and_source_immutability(database_url):
    import psycopg
    from psycopg.errors import CheckViolation, ForeignKeyViolation

    def insert_file(conn, series_key, content, supersedes=None):
        return conn.execute(
            """
            INSERT INTO kic.input_file (series_key, sha256, content, supersedes_file_id)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (series_key, sha256(content).hexdigest(), content, supersedes),
        ).fetchone()[0]

    with psycopg.connect(database_url, autocommit=True) as conn:
        tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'kic' ORDER BY tablename"
        ).fetchall()
        assert tables == [("input_file",), ("source_block",)]

        file_id = insert_file(conn, "synthetic-revisions", b"synthetic original")
        revision_id = insert_file(conn, "synthetic-revisions", b"synthetic revision", file_id)
        assert revision_id > file_id
        with pytest.raises(ForeignKeyViolation):
            insert_file(conn, "synthetic-other-series", b"synthetic revision", file_id)
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO kic.input_file (series_key, sha256, content) VALUES (%s, %s, %s)",
                ("invalid-hash", "0" * 64, b"synthetic original"),
            )

        with pytest.raises(CheckViolation):
            conn.execute(
                """
                INSERT INTO kic.source_block (file_id, page, locator, kind, raw_text)
                VALUES (%s, 0, 'synthetic cell', 'cell', 'original')
                """,
                (file_id,),
            )
        block_id = conn.execute(
            """
            INSERT INTO kic.source_block (file_id, page, locator, kind, raw_text)
            VALUES (%s, 1, 'synthetic cell', 'cell', 'original') RETURNING id
            """,
            (file_id,),
        ).fetchone()[0]
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE kic.source_block SET raw_text = 'changed' WHERE id = %s",
                (block_id,),
            )
        with pytest.raises(CheckViolation):
            conn.execute("DELETE FROM kic.source_block WHERE id = %s", (block_id,))
        with pytest.raises(CheckViolation):
            conn.execute(
                "UPDATE kic.input_file SET content = %s, sha256 = %s WHERE id = %s",
                (b"changed", sha256(b"changed").hexdigest(), file_id),
            )
        with pytest.raises(CheckViolation):
            conn.execute("DELETE FROM kic.input_file WHERE id = %s", (revision_id,))
        conn.execute("UPDATE kic.input_file SET as_of_date = '2026-03-31' WHERE id = %s", (file_id,))
        with pytest.raises(CheckViolation):
            conn.execute("UPDATE kic.input_file SET as_of_date = '2026-06-30' WHERE id = %s", (file_id,))
        assert conn.execute(
            "SELECT content, as_of_date FROM kic.input_file WHERE id = %s", (file_id,)
        ).fetchone() == (b"synthetic original", date(2026, 3, 31))
        assert conn.execute(
            "SELECT raw_text FROM kic.source_block WHERE id = %s", (block_id,)
        ).fetchone() == ("original",)


def test_connection_rolls_back_and_closes_on_failed_write(configured_db):
    payload = b"synthetic rollback"
    with pytest.raises(RuntimeError, match="synthetic failure"):
        with database_connection() as conn:
            conn.execute(
                "INSERT INTO kic.input_file (series_key, sha256, content) VALUES (%s, %s, %s)",
                ("synthetic-rollback", sha256(payload).hexdigest(), payload),
            )
            raise RuntimeError("synthetic failure")

    assert conn.closed
    with database_connection() as check:
        assert check.execute(
            "SELECT id FROM kic.input_file WHERE series_key = 'synthetic-rollback'"
        ).fetchone() is None
