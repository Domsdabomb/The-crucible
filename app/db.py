"""
Database helpers — thin wrapper around sqlite3.

Usage inside a request:
    db = get_db()
    db.execute(...)

Outside a request (e.g. init_app):
    with app.app_context():
        init_db()
"""

import sqlite3
import os
import click
from flask import current_app, g


def get_db() -> sqlite3.Connection:
    """Return (or create) the per-request DB connection stored in Flask g."""
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config["DATABASE"],
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA journal_mode = WAL")
    return g.db


def close_db(e=None) -> None:
    """Close the DB connection at the end of the request."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db() -> None:
    """Drop and recreate all tables from schema.sql."""
    db = get_db()
    schema_path = os.path.join(os.path.dirname(__file__), "..", "db", "schema.sql")
    with open(schema_path, "r") as f:
        db.executescript(f.read())


def _invoices_job_index_is_unique(db: sqlite3.Connection) -> bool:
    """Return True if idx_invoices_job exists and enforces uniqueness."""
    rows = db.execute("PRAGMA index_list(invoices)").fetchall()
    return any(
        row["name"] == "idx_invoices_job" and row["unique"]
        for row in rows
    )


def migrate_db() -> None:
    """Apply safe in-place migrations to an existing database.

    Called on app startup. Fresh databases (file missing or invoices table
    missing) are skipped. Raises RuntimeError with a clear message if
    duplicate invoices exist for the same job.
    """
    db_path = current_app.config["DATABASE"]
    if db_path != ":memory:" and not os.path.exists(db_path):
        return

    db = get_db()
    table_exists = db.execute(
        "SELECT 1 FROM sqlite_master "
        "WHERE type = 'table' AND name = 'invoices'"
    ).fetchone()
    if table_exists is None:
        return
    if _invoices_job_index_is_unique(db):
        return

    # Serialize concurrent startups so two workers do not race on the index.
    db.execute("BEGIN IMMEDIATE")
    try:
        if _invoices_job_index_is_unique(db):
            db.rollback()
            return

        duplicates = db.execute(
            "SELECT job_id, COUNT(*) AS cnt, GROUP_CONCAT(id, ', ') AS invoice_ids "
            "FROM invoices GROUP BY job_id HAVING COUNT(*) > 1 "
            "ORDER BY job_id"
        ).fetchall()
        if duplicates:
            details = "; ".join(
                f"job {row['job_id']} (invoice IDs {row['invoice_ids']})"
                for row in duplicates
            )
            raise RuntimeError(
                "Database migration failed: cannot create unique index "
                "idx_invoices_job on invoices(job_id) because duplicate "
                f"invoices exist for the same job: {details}. Remove or merge "
                "the duplicate invoices, then start the app again."
            )

        # Earlier databases had a non-unique index with the same name.
        # CREATE UNIQUE INDEX IF NOT EXISTS would silently keep it.
        index_names = {
            row["name"]
            for row in db.execute("PRAGMA index_list(invoices)").fetchall()
        }
        if "idx_invoices_job" in index_names:
            db.execute("DROP INDEX idx_invoices_job")
        db.execute("CREATE UNIQUE INDEX idx_invoices_job ON invoices (job_id)")
        db.commit()
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise


@click.command("init-db")
def init_db_command():
    """CLI: flask init-db — wipe and recreate the schema."""
    init_db()
    click.echo("Database initialised.")


def init_app(app) -> None:
    """Register DB lifecycle hooks with the Flask app."""
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
