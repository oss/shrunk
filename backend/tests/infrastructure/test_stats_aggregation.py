"""Statistics aggregation and date-boundary regressions."""

from bson import ObjectId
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
    day1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    day2 = datetime(2026, 1, 2, tzinfo=timezone.utc)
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
    assert rows == [
        {"_id": {"year": 2026, "month": 1, "day": 1}, "all_visits": 5001, "first_time_visits": 2},
        {"_id": {"year": 2026, "month": 1, "day": 2}, "all_visits": 3, "first_time_visits": 1},
    ]
    filtered = run_database_operation(db, get_daily_visits, identifier, (start, end), "mail")
    assert filtered[1]["all_visits"] == 2
    assert filtered[1]["first_time_visits"] == 0
