"""
Migration-safe schema helpers.

The project has no migration framework: ``db.create_all()`` creates missing
tables but never adds columns to a table that already exists. Deployments
created before the post-viewing follow-up columns existed therefore need the
new columns added in place. ``ensure_lead_columns()`` does exactly that, is
idempotent, and is safe to call on every startup.
"""
import logging

from sqlalchemy import inspect, text

from app.models import db

logger = logging.getLogger(__name__)

# Columns added after the initial release: name -> DDL type fragment.
# The SQL is intentionally dialect-neutral (valid on SQLite and PostgreSQL).
LEAD_ADDED_COLUMNS = {
    "follow_up_1h_sent": "BOOLEAN DEFAULT FALSE",
    "follow_up_3d_sent": "BOOLEAN DEFAULT FALSE",
    "follow_up_1h_attempts": "INTEGER DEFAULT 0",
    "follow_up_3d_attempts": "INTEGER DEFAULT 0",
    "follow_up_stage": "VARCHAR(20)",
    "follow_up_last_sent_at": "TIMESTAMP",
    "follow_up_response": "VARCHAR(255)",
}


def ensure_lead_columns(engine=None) -> list:
    """
    Add any missing follow-up columns to an existing ``leads`` table.

    Returns the list of column names that were added (empty when the schema
    is already up to date). Failures are logged, never raised: a missing
    column must not take the app down at startup.
    """
    engine = engine or db.engine
    added = []

    try:
        inspector = inspect(engine)
        if "leads" not in inspector.get_table_names():
            return added
        existing = {col["name"] for col in inspector.get_columns("leads")}
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not inspect 'leads' table: %s", exc)
        return added

    missing = [name for name in LEAD_ADDED_COLUMNS if name not in existing]
    if not missing:
        return added

    with engine.begin() as conn:
        for name in missing:
            ddl = LEAD_ADDED_COLUMNS[name]
            try:
                conn.execute(text(f"ALTER TABLE leads ADD COLUMN {name} {ddl}"))
                added.append(name)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("Could not add column leads.%s: %s", name, exc)

    if added:
        logger.info("Added missing leads columns: %s", ", ".join(added))
    return added
