"""Applies pending database migrations.

Invoked once from ``entrypoint.sh`` before the app server starts. Multi-replica
deployments can start several backend pods at once during a rollout, so
migrations are also guarded by a Mongo-based lock to keep concurrent startups
from applying the same migration twice at once.
"""

import logging
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymongo
from pymongo.errors import DuplicateKeyError
from pymongo_migrate.mongo_migrate import MongoMigrate

from shrunk.logging import JsonFormatter
from shrunk.database import ensure_indexes
from shrunk.migrations.canonicalize_reviewed_destinations import upgrade as backfill_reviewed_destinations
from shrunk.settings import Settings, load_settings

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

LOCK_COLLECTION = "migration_locks"
LOCK_ID = "migration_lock"
LOCK_STALE_AFTER = timedelta(minutes=60)
LOCK_WAIT_TIMEOUT = timedelta(minutes=10)
LOCK_POLL_INTERVAL_SECONDS = 1.0


class MigrationLockTimeout(RuntimeError):
    """Raised when another process holds the migration lock for too long."""


def _make_client(settings: Settings | None = None) -> pymongo.MongoClient:
    return pymongo.MongoClient(**(settings or load_settings()).mongo_options())


def _acquire_lock(lock_collection: pymongo.collection.Collection) -> None:
    """Block until this process is the sole holder of the migration lock.

    Mongo's default unique `_id` index makes the insert an atomic
    compare-and-set: exactly one concurrent caller can insert the lock
    document, so this doubles as a mutex without needing a separate unique
    index. A stale lock (holder crashed without releasing) is reclaimed
    after ``LOCK_STALE_AFTER``.
    """
    deadline = time.monotonic() + LOCK_WAIT_TIMEOUT.total_seconds()
    while True:
        now = datetime.now(timezone.utc)
        try:
            lock_collection.insert_one({"_id": LOCK_ID, "acquired_at": now})
            return
        except DuplicateKeyError:
            pass

        existing = lock_collection.find_one({"_id": LOCK_ID})
        if existing is not None and now - existing["acquired_at"] > LOCK_STALE_AFTER:
            # Previous holder crashed/was killed without releasing the lock.
            # Delete conditioned on the timestamp we just read, so we don't
            # clobber a legitimate lock acquired concurrently by someone else.
            lock_collection.delete_one({"_id": LOCK_ID, "acquired_at": existing["acquired_at"]})
            continue

        if time.monotonic() >= deadline:
            raise MigrationLockTimeout(f"Timed out after {LOCK_WAIT_TIMEOUT} waiting for lock.")
        time.sleep(LOCK_POLL_INTERVAL_SECONDS)


def _release_lock(lock_collection: pymongo.collection.Collection) -> None:
    lock_collection.delete_one({"_id": LOCK_ID})


def run_migrations(settings: Settings | None = None) -> None:
    """Run all pending migrations under a Mongo-backed process lock."""
    settings = settings or load_settings()
    settings.validate_startup()
    db_name = settings.db_name
    client = _make_client(settings)
    try:
        lock_collection = client[db_name][LOCK_COLLECTION]
        _acquire_lock(lock_collection)
        try:
            migrator = MongoMigrate(
                client=client,
                database=db_name,
                migrations_dir=str(MIGRATIONS_DIR),
            )
            migrator.upgrade()
            ensure_indexes(client[db_name])
            # Reconcile records created by an older writer during a mixed-version rollout.
            backfill_reviewed_destinations(client[db_name])
        finally:
            _release_lock(lock_collection)
    finally:
        client.close()


if __name__ == "__main__":
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root_logger = logging.getLogger()
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.INFO)
    run_migrations()
