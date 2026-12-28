"""Statistics aggregation and date-boundary regressions."""

from bson import ObjectId
import pytest
from tests.helpers import run_database_operation
from shrunk.client.links_async import get_geoip_stats, get_daily_visits
from shrunk.client.links import link_geoip_pipeline


def test_geoip_buckets_have_stable_order(db):
    identifier = ObjectId()
    db.db.visits.insert_many(
        [
            {"link_id": identifier, "country_code": country, "state_code": state}
            for country, state in [("US", "NY"), ("GB", None), ("US", "NJ"), ("CA", "ON"), ("US", "NJ")]
        ]
    )
    expected = {
        "us": [{"code": "NJ", "value": 2}, {"code": "NY", "value": 1}],
        "world": [{"code": "CA", "value": 1}, {"code": "GB", "value": 1}, {"code": "US", "value": 3}],
    }
    for _ in range(3):
        assert run_database_operation(db, get_geoip_stats, identifier, None) == expected
    for branch in link_geoip_pipeline(identifier)[-1]["$facet"].values():
        assert {"$sort": {"_id": 1}} in branch


def test_daily_default_range_and_naive_inputs_use_utc(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from tests.helpers import FixedClock
    from shrunk.util import stats

    monkeypatch.setattr(stats, "datetime", FixedClock)
    start, end = stats.daily_visit_range()
    assert end == datetime(2026, 10, 13, 14, tzinfo=timezone.utc)
    assert start == end - timedelta(days=365)
    assert stats.daily_visit_range("2026-10-12", "2026-10-13T14:00:00Z") == (
        datetime(2026, 10, 12, tzinfo=timezone.utc),
        end,
    )
    assert stats.daily_visit_range("2026-10-13T10:00:00-04:00", "2026-10-13T14:00:00") == (end, end)


def test_corrected_daily_helper_uses_utc_year_cutoff(db, monkeypatch):
    from datetime import datetime, timezone
    from tests.helpers import FixedClock
    from shrunk.util import stats

    monkeypatch.setattr(stats, "datetime", FixedClock)
    identifier = ObjectId()
    db.db.visits.insert_one(
        {"link_id": identifier, "tracking_id": "too-old", "time": datetime(2025, 10, 13, 12, tzinfo=timezone.utc)}
    )
    assert run_database_operation(db, get_daily_visits, identifier, stats.daily_visit_range(), None) == []


def test_daily_counts_repeated_visitors_without_collecting_their_visits(db):
    from datetime import datetime, timezone

    identifier = ObjectId()
    # Noon UTC is the same calendar day in Eastern time.
    day1 = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    day2 = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
    db.db.visits.insert_many(
        {"link_id": identifier, "tracking_id": "repeated", "time": day1, "source": "mail", "padding": "x" * 1024}
        for _ in range(5000)
    )
    db.db.visits.insert_many(
        [
            {"link_id": identifier, "tracking_id": "repeated", "time": day2, "source": "mail"},
            {"link_id": identifier, "tracking_id": "new", "time": day2, "source": "web"},
            {"link_id": identifier, "time": day1, "source": "mail"},
            {"link_id": identifier, "tracking_id": None, "time": day2, "source": "mail"},
        ]
    )
    start = datetime(2025, 12, 31, tzinfo=timezone.utc)
    end = datetime(2026, 1, 3, tzinfo=timezone.utc)
    rows = run_database_operation(db, get_daily_visits, identifier, (start, end), None)
    # Visits without a tracking_id (missing or null) count as one visitor.
    assert rows == [
        {"_id": {"year": 2026, "month": 1, "day": 1}, "all_visits": 5001, "first_time_visits": 2, "unique_visits": 2},
        {"_id": {"year": 2026, "month": 1, "day": 2}, "all_visits": 3, "first_time_visits": 1, "unique_visits": 3},
    ]
    filtered = run_database_operation(db, get_daily_visits, identifier, (start, end), "mail")
    assert filtered[1]["all_visits"] == 2
    assert filtered[1]["first_time_visits"] == 0
    # A returning visitor is unique on each day they visit, though only first-time on the first.
    assert filtered[1]["unique_visits"] == 2


@pytest.mark.parametrize(
    ("instant", "day"),
    [
        # 23:30 Eastern (EST, UTC-5) on Dec 1 is already Dec 2 in UTC.
        ("2026-12-02T04:30:00+00:00", (2026, 12, 1)),
        ("2026-12-02T05:00:00+00:00", (2026, 12, 2)),
        # Daylight saving starts 2026-03-08: midnight Eastern is 05:00Z before, 04:00Z after.
        ("2026-03-08T04:59:00+00:00", (2026, 3, 7)),
        ("2026-03-09T03:59:00+00:00", (2026, 3, 8)),
        ("2026-03-09T04:00:00+00:00", (2026, 3, 9)),
        # Daylight saving ends 2026-11-01: midnight Eastern is 04:00Z before, 05:00Z after.
        ("2026-11-01T03:59:00+00:00", (2026, 10, 31)),
        ("2026-11-02T04:59:00+00:00", (2026, 11, 1)),
        ("2026-11-02T05:00:00+00:00", (2026, 11, 2)),
    ],
)
def test_daily_counts_use_eastern_days(db, instant, day):
    from datetime import datetime, timedelta

    identifier = ObjectId()
    time = datetime.fromisoformat(instant)
    db.db.visits.insert_one({"link_id": identifier, "tracking_id": "one", "time": time})
    rows = run_database_operation(
        db, get_daily_visits, identifier, (time - timedelta(days=2), time + timedelta(days=2)), None
    )
    assert [tuple(row["_id"].values()) for row in rows] == [day]


def test_first_time_visitors_are_new_to_the_link_not_the_range(db):
    from datetime import datetime, timezone

    identifier = ObjectId()
    # Noon UTC is the same calendar day in Eastern time.
    db.db.visits.insert_many(
        [
            {
                "link_id": identifier,
                "tracking_id": "returning",
                "time": datetime(2026, 11, 30, 12, tzinfo=timezone.utc),
            },
            {"link_id": identifier, "tracking_id": "returning", "time": datetime(2026, 12, 1, 12, tzinfo=timezone.utc)},
            {"link_id": identifier, "tracking_id": "new", "time": datetime(2026, 12, 1, 13, tzinfo=timezone.utc)},
        ]
    )
    # Dec 1-2 Eastern.
    start = datetime(2026, 12, 1, 5, tzinfo=timezone.utc)
    end = datetime(2026, 12, 3, 4, 59, 59, tzinfo=timezone.utc)
    rows = run_database_operation(db, get_daily_visits, identifier, (start, end), None)
    assert rows == [
        {"_id": {"year": 2026, "month": 12, "day": 1}, "all_visits": 2, "first_time_visits": 1, "unique_visits": 2},
    ]
