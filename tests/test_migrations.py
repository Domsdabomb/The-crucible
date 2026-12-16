"""Tests for startup database migrations (app.db.migrate_db)."""

import sqlite3
from pathlib import Path

import pytest

from app import create_app
from app.db import get_db

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "db" / "schema.sql"


def _make_legacy_db(db_path: Path, invoice_job_ids: list[int]) -> None:
    """Build an existing database with the old non-unique invoices(job_id) index."""
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA_PATH.read_text())
        conn.execute("DROP INDEX idx_invoices_job")
        conn.execute("CREATE INDEX idx_invoices_job ON invoices (job_id)")
        conn.execute(
            "INSERT INTO customers (id, name, phone) "
            "VALUES (1, 'Legacy Customer', '+12505550001')"
        )
        conn.execute(
            "INSERT INTO devices (id, customer_id, make, model) "
            "VALUES (1, 1, 'Apple', 'iPhone 12')"
        )
        conn.execute(
            "INSERT INTO repair_jobs (id, device_id, customer_id) "
            "VALUES (1, 1, 1)"
        )
        for job_id in invoice_job_ids:
            conn.execute(
                "INSERT INTO invoices (job_id, customer_id) VALUES (?, 1)",
                (job_id,),
            )
        conn.commit()
    finally:
        conn.close()


def _index_is_unique(db_path: Path) -> bool:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("PRAGMA index_list(invoices)").fetchall()
    finally:
        conn.close()
    return any(row[1] == "idx_invoices_job" and row[2] == 1 for row in rows)


def _start_app(db_path: Path):
    return create_app({
        "TESTING": True,
        "DATABASE": str(db_path),
        "SECRET_KEY": "test-secret-key",
    })


def test_startup_migration_adds_unique_invoice_job_index(tmp_path):
    db_path = tmp_path / "legacy.db"
    _make_legacy_db(db_path, [1])
    assert not _index_is_unique(db_path)

    app = _start_app(db_path)

    assert _index_is_unique(db_path)
    with app.app_context():
        db = get_db()
        count = db.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        assert count == 1
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO invoices (job_id, customer_id) VALUES (1, 1)"
            )
        db.rollback()


def test_startup_migration_fails_clearly_on_duplicate_invoices(tmp_path):
    db_path = tmp_path / "duplicates.db"
    _make_legacy_db(db_path, [1, 1])

    with pytest.raises(RuntimeError) as exc_info:
        _start_app(db_path)

    message = str(exc_info.value)
    assert "duplicate invoices" in message
    assert "job 1" in message
    assert "1, 2" in message

    # Startup fails without deleting data or leaving a broken index change.
    assert not _index_is_unique(db_path)
    conn = sqlite3.connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
    finally:
        conn.close()
    assert count == 2
