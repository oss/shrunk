"""Give existing API tokens without expiries a one-year transition period."""

from datetime import datetime, timedelta, timezone

import pymongo

name = "expire_legacy_access_tokens"
dependencies = ["canonicalize_reviewed_destinations"]


def upgrade(db: pymongo.database.Database) -> None:
    db.access_tokens.update_many(
        {"expires_at": None},
        {"$set": {"expires_at": datetime.now(timezone.utc) + timedelta(days=365)}},
    )


def downgrade(db: pymongo.database.Database) -> None:
    # Removing expiries would restore indefinite tokens, so keep them on downgrade.
    return None
