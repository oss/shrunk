"""Production host checks run through the actual HTTP server."""

from tests.wire import servers


def test_production_host_validation(config_file, tmp_path):
    with servers(
        config_file,
        tmp_path,
        SHRUNK_ENV="production",
        SHRUNK_RATE_LIMIT_MULTIPLIER="1",
        SHRUNK_DEV_LOGINS="0",
        SHRUNK_DEBUG="0",
        SHRUNK_TESTING="0",
        SHRUNK_SEED_DATABASE="0",
        SHRUNK_SECRET_KEY="disposable-test-signing-key-0123456789",
        SESSION_COOKIE_SECURE="1",
        SHRUNK_PUBLIC_ORIGIN="https://go.example",
        SHRUNK_ALLOWED_HOSTS="short.example",
        SHRUNK_FORWARDED_ALLOW_IPS="127.0.0.1",
    ) as (client, _db):
        assert client.get("/api/core/enabled", headers={"Host": "go.example"}).status_code == 200
        assert client.get("/api/core/enabled", headers={"Host": "short.example"}).status_code == 200
        assert client.get("/api/core/enabled", headers={"Host": "evil.example"}).status_code == 400
        assert client.get("/api/core/health", headers={"Host": "internal.probe"}).status_code == 200
        _db.organizations.insert_one({"name": "cs-org", "deleted": False, "domains": [{"domain": "cs"}]})
        _db.urls.insert_one(
            {
                "alias": "cslink",
                "long_url": "https://example.com/path",
                "domain": "cs",
                "owner": {"type": "netid", "_id": "DEV_USER"},
                "deleted": False,
                "visits": 0,
                "unique_visits": 0,
            }
        )
        # Runtime org domains reach redirects only, matching Flask's first-label check.
        assert client.get("/cslink", headers={"Host": "cs.example"}).status_code == 302
        assert client.get("/cslink", headers={"Host": "cs.other.example"}).status_code == 302
        assert client.get("/api/core/enabled", headers={"Host": "cs.example"}).status_code == 400
        assert client.post("/cslink", headers={"Host": "cs.example"}).status_code == 400
        assert client.get("/cslink", headers={"Host": "nope.example"}).status_code == 400
