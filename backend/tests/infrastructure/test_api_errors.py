"""Browser API errors stay safe when a route raises unexpectedly."""

from fastapi import FastAPI
import pytest
from fastapi.testclient import TestClient

from shrunk.app import create_app


@pytest.mark.mongo  # The real app's rate limiter reads MongoDB.
def test_unexpected_core_api_error_is_safe(app: FastAPI, monkeypatch) -> None:
    import shrunk.http as http
    import shrunk.app as application

    async def skip_statistics(*_args, **_kwargs):
        pass

    def fail() -> None:
        raise RuntimeError("database credentials must never reach the browser")

    monkeypatch.setattr(http, "record_endpoint_visit", skip_statistics)
    monkeypatch.setattr(application, "record_endpoint_visit", skip_statistics)
    test_app = create_app(app.state.settings)
    test_app.add_api_route("/api/core/test-error", fail, methods=["GET"])
    with TestClient(test_app, base_url="http://localhost") as client:
        response = client.get("/api/core/test-error")

    assert response.status_code == 500
    assert response.headers["content-type"].startswith("application/json")
    error = response.json()["error"]
    assert error["code"] == "INTERNAL_SERVER_ERROR"
    assert "credentials" not in error["message"]
