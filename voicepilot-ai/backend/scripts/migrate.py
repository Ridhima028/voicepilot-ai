"""
Brings the database schema up to date: creates missing tables, then adds
missing columns and indexes (migrations.py — additive only, never drops).

The API also runs this at startup; the deploy script runs it explicitly so a
failure stops the deploy with a clear error instead of hiding in API logs.

    python -m scripts.migrate
"""

import models.lecture  # noqa: F401 — register tables on Base.metadata
import models.user  # noqa: F401
from database import Base, engine
from migrations import run_additive_migrations

if __name__ == "__main__":
    Base.metadata.create_all(bind=engine)
    run_additive_migrations()
    print("Database schema is up to date.")
