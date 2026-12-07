"""Compare generated metadata with real public API error responses."""

import jsonschema
import pytest

from tests.wire import isolated, servers
from tests.sessions.test_identity_routes_http import authenticate
from tests.organizations.test_org_routes import seed_orgs, ORG
from tests.organizations.test_token_routes import seed_token, token_hash, TOKEN  # noqa: F401
from tests.links.test_link_routes import seed_link, LINK
from shrunk.app import create_app
from shrunk.settings import load_settings


@pytest.fixture(scope="module")
def contract_servers(config_file, tmp_path_factory):
    with servers(config_file, tmp_path_factory.mktemp("public-schema")) as pair:
        yield pair


def test_public_error_responses_match_openapi(contract_servers, config_file):
    schema = create_app(load_settings(config_file)).openapi()
    with isolated(contract_servers) as (client, _db):
        response = client.post("/api/v1/links", json={"extra": True})
        operation = schema["paths"]["/api/v1/links"]["post"]
        assert response.status_code == 400
        assert response.headers["content-type"].startswith("text/html")
        jsonschema.validate(response.text, operation["responses"]["400"]["content"]["text/html"]["schema"])

        response = client.get("/api/v1/users")
        operation = schema["paths"]["/api/v1/users"]["get"]
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/json")
        jsonschema.validate(response.json(), operation["responses"]["401"]["content"]["application/json"]["schema"])


def test_head_error_has_no_body_as_documented(contract_servers, config_file):
    operation = create_app(load_settings(config_file)).openapi()["paths"]["/api/v1/users"]["head"]
    with isolated(contract_servers) as (client, _db):
        response = client.head("/api/v1/users")
        assert response.status_code == 401
        assert response.content == b""
        assert "content" not in operation["responses"]["401"]


def test_core_request_errors_match_documented_statuses(contract_servers, config_file):
    paths = create_app(load_settings(config_file)).openapi()["paths"]
    org_list = paths["/api/core/org/list"]["post"]
    user_list = paths["/api/core/user/all"]["post"]
    with isolated(contract_servers) as pair:
        client, _db = pair
        valid = {"which": "user"}
        jsonschema.validate(valid, org_list["requestBody"]["content"]["application/json"]["schema"])
        assert client.post("/api/core/org/list", json=valid).status_code == 401
        assert "401" in org_list["responses"]
        assert client.post("/api/core/org/list", json={"which": "invalid"}).status_code == 400
        assert "400" in org_list["responses"]
        authenticate(pair, "admin")
        response = client.post("/api/core/user/all", content="{}", headers={"Content-Type": "text/plain"})
        assert response.status_code == 415
        assert "415" in user_list["responses"]


def test_org_rename_errors_match_documented_responses(contract_servers, config_file):
    operation = create_app(load_settings(config_file)).openapi()["paths"][
        "/api/core/org/{org_id}/rename/{new_org_name}"
    ]["put"]
    with isolated(contract_servers) as pair:
        client, _db = pair
        seed_orgs(pair)
        authenticate(pair, "admin")
        for path, status in (
            (f"/api/core/org/{ORG}/rename/bad!name", 400),
            ("/api/core/org/665200000000000000000999/rename/Renamed", 404),
        ):
            response = client.put(path)
            assert response.status_code == status, response.text
            documented = operation["responses"][str(status)]["content"]["application/json"]["schema"]
            jsonschema.validate(response.json(), documented)
    assert "409" in operation["responses"]  # body checked in tests/organizations/test_organization_edge_cases.py


def test_core_session_errors_match_documented_content(contract_servers, config_file):
    paths = create_app(load_settings(config_file)).openapi()["paths"]
    operation = paths["/api/core/org/{org_id}"]["get"]
    path = "/api/core/org/665200000000000000000301"
    with isolated(contract_servers) as pair:
        client, _db = pair
        for actor, status in ((None, 401), ("user", 403)):
            if actor:
                authenticate(pair, actor)
            response = client.get(path)
            assert response.status_code == status
            media = response.headers["content-type"].split(";")[0]
            jsonschema.validate(response.json(), operation["responses"][str(status)]["content"][media]["schema"])


def test_core_success_responses_match_documented_models(contract_servers, config_file):
    schema = create_app(load_settings(config_file)).openapi()
    with isolated(contract_servers) as pair:
        client, _db = pair
        seed_orgs(pair)
        authenticate(pair, "user")
        for method, path, schema_path, body in [
            ("GET", "/api/core/health", "/api/core/health", None),
            ("POST", f"/api/core/org/{ORG}/links/search", "/api/core/org/{org_id}/links/search", {}),
        ]:
            response = client.request(method, path, json=body) if body is not None else client.request(method, path)
            assert response.status_code == 200
            response_schema = schema["paths"][schema_path][method.lower()]["responses"]["200"]["content"][
                "application/json"
            ]["schema"]
            component = response_schema["$ref"].removeprefix("#/components/schemas/")
            jsonschema.validate(response.json(), schema["components"]["schemas"][component])


def test_public_not_found_formats_match_contract(contract_servers, config_file, token_hash):
    schema = create_app(load_settings(config_file)).openapi()
    operation = schema["paths"]["/api/v1/links/{link_id}"]["get"]
    with isolated(contract_servers) as pair:
        client, db = pair
        db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
        seed_token(pair, token_hash, permissions=["read:links"], owner={"type": "netid", "_id": "DEV_ADMIN"})
        headers = {"Authorization": "Bearer " + TOKEN}
        for identifier, media in [("665300000000000000000099", "application/json"), ("invalid", "text/html")]:
            response = client.get(f"/api/v1/links/{identifier}", headers=headers)
            assert response.status_code == 404
            assert response.headers["content-type"].split(";")[0] == media
            body = response.json() if media == "application/json" else response.text
            jsonschema.validate(body, operation["responses"]["404"]["content"][media]["schema"])


def test_public_success_responses_match_documented_models(contract_servers, config_file, token_hash):
    schema = create_app(load_settings(config_file)).openapi()
    with isolated(contract_servers) as pair:
        client, db = pair
        seed_orgs(pair)
        seed_link(pair, owner={"type": "org", "_id": ORG}, is_tracking_pixel_link=False)
        db.users.insert_one({"netid": "DEV_ADMIN", "roles": [{"role": "admin"}]})
        seed_token(
            pair,
            token_hash,
            permissions=["read:users", "read:organizations", "read:links"],
            owner={"type": "netid", "_id": "DEV_ADMIN"},
        )
        headers = {"Authorization": "Bearer " + TOKEN}
        for path, schema_path in [
            ("/api/v1/users", "/api/v1/users"),
            ("/api/v1/users?filter=netid,roles", "/api/v1/users"),
            ("/api/v1/organizations", "/api/v1/organizations"),
            (f"/api/v1/organizations/{ORG}/links", "/api/v1/organizations/{org_id}/links"),
            (f"/api/v1/links/{LINK}", "/api/v1/links/{link_id}"),
        ]:
            response = client.get(path, headers=headers)
            assert response.status_code == 200, (path, response.text)
            response_schema = schema["paths"][schema_path]["get"]["responses"]["200"]["content"]["application/json"][
                "schema"
            ]
            jsonschema.validate(response.json(), {**schema, **response_schema})
