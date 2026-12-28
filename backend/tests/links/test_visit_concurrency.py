"""Concurrent real redirects preserve one identity and every event on both runtimes."""

from concurrent.futures import ThreadPoolExecutor
import pytest

from tests.wire import BACKEND, isolated
from tests.helpers import wait_for_visit_count
from tests.wire import servers
from tests.links.test_link_routes import seed_link, LINK


@pytest.fixture(scope="module")
def visit_servers(config_file, tmp_path_factory, request):
    with servers(
        config_file,
        tmp_path_factory.mktemp("visit-servers"),
    ) as pair:
        yield pair


def test_concurrent_redirects_and_clear_preserve_exact_counts(visit_servers):
    with isolated(visit_servers) as pair:
        seed_link(pair, visits=0, unique_visits=0)
        client, db = pair
        client.cookies.set("shrunkid", "665300000000000000000099")
        with ThreadPoolExecutor(max_workers=32) as pool:
            responses = list(pool.map(lambda _: client.get("/link-alias"), range(200)))
        assert all(response.status_code == 302 for response in responses)
        wait_for_visit_count(db, LINK, 200)
        row = db.urls.find_one({"_id": LINK})
        assert row["visits"] == db.visits.count_documents({"link_id": LINK}) == 200
        assert row["unique_visits"] == 1
        assert client.post("/api/core/devlogins/admin").status_code == 200
        assert client.post(f"/api/core/link/{LINK}/clear_visits").status_code == 204
        assert db.link_visitors.count_documents({"link_id": LINK}) == 0
        assert db.visits.count_documents({"link_id": LINK}) == 0
        assert client.get("/link-alias").status_code == 302
        wait_for_visit_count(db, LINK, 1)
        row = db.urls.find_one({"_id": LINK})
        assert row["visits"] == row["unique_visits"] == 1
