"""Generated operation IDs remain unique and stable across app instances."""

import jsonschema
import pytest
from copy import deepcopy
from fastapi.openapi.models import OpenAPI
from pydantic import ValidationError
from types import SimpleNamespace

from scripts import export_openapi
from shrunk.app import create_app
from shrunk.models.public_link import CREATE_LINK_SCHEMA, CREATE_TRACKING_PIXEL_SCHEMA, UPDATE_LINK_SCHEMA
from shrunk.models.public_org import CREATE_ORGANIZATION_SCHEMA
from shrunk.models.search import SEARCH_SCHEMA, SEARCH_ORG_SCHEMA
from shrunk.models.link import BULK_DELETE_SCHEMA, MODIFY_BULK_ACL_SCHEMA, TRANSFER_BULK_SCHEMA, creation_schema
from shrunk.models.org import CREATE_ORG_SCHEMA, LIST_ORGS_SCHEMA, MODIFY_ORG_MEMBER_SCHEMA, VALIDATE_NETID_SCHEMA
from shrunk.models.admin import OVERVIEW_STATS_SCHEMA
from shrunk.models.role import PUT_ROLE_ENTITY_SCHEMA


def test_export_validates_production_shaped_schema(db, monkeypatch, tmp_path):
    output = tmp_path / "openapi.json"
    monkeypatch.setattr(export_openapi, "load_settings", lambda _path: db.settings)
    monkeypatch.setattr("sys.argv", ["export_openapi", "--config", "test.env", "--output", str(output)])
    export_openapi.main()
    import json

    schema = json.loads(output.read_text())
    OpenAPI.model_validate(schema)
    assert "/api/core/dev_login" not in schema["paths"]
    original = deepcopy(schema)

    output.unlink()
    monkeypatch.setattr(export_openapi, "create_app", lambda _settings: SimpleNamespace(openapi=lambda: {}))
    with pytest.raises(ValidationError):
        export_openapi.main()
    assert not output.exists()

    schema["paths"]["/api/v1/users"].pop("get")
    app = create_app(db.settings.model_copy(update={"testing": False, "dev_logins": False}))
    monkeypatch.setattr(
        export_openapi, "create_app", lambda _settings: SimpleNamespace(openapi=lambda: schema, state=app.state)
    )
    with pytest.raises(ValueError, match="Missing OpenAPI operation: GET /api/v1/users"):
        export_openapi.main()
    assert not output.exists()

    schema.clear()
    schema.update(deepcopy(original))
    schema["paths"]["/api/v1/users"]["get"]["operationId"] = schema["paths"]["/api/v1/users"]["head"]["operationId"]
    with pytest.raises(ValueError, match="duplicate OpenAPI operation ID"):
        export_openapi.main()
    assert not output.exists()

    schema.clear()
    schema.update(original)
    schema["paths"]["/api/v1/users"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = {
        "$ref": "#/components/schemas/Missing"
    }
    with pytest.raises(ValueError, match="Unresolved OpenAPI reference"):
        export_openapi.main()
    assert not output.exists()


def test_operation_ids_are_unique_and_stable(db):
    def operation_ids():
        schema = create_app(db.settings).openapi()
        return {
            (path, method): operation["operationId"]
            for path, path_item in schema["paths"].items()
            for method, operation in path_item.items()
            if method in {"get", "put", "post", "delete", "options", "head", "patch", "trace"}
        }

    first = operation_ids()
    assert first[("/api/v1/users", "get")] != first[("/api/v1/users", "head")]
    assert len(first.values()) == len(set(first.values()))
    assert first == operation_ids()


def test_public_operations_declare_bearer_auth_but_options_do_not(db):
    schema = create_app(db.settings).openapi()
    assert schema["components"]["securitySchemes"]["BearerAuth"] == {"type": "http", "scheme": "bearer"}
    for path, item in schema["paths"].items():
        if path.startswith("/api/v1/"):
            for method, operation in item.items():
                if method in {"get", "post", "patch", "delete", "put", "head"}:
                    assert operation["security"] == [{"BearerAuth": []}]
                elif method == "options":
                    assert "security" not in operation


def test_head_responses_do_not_declare_bodies(db):
    paths = create_app(db.settings).openapi()["paths"]
    head_operations = [item["head"] for item in paths.values() if "head" in item]
    assert head_operations
    for operation in head_operations:
        assert all("content" not in response for response in operation["responses"].values())


@pytest.mark.parametrize(
    ("path", "method", "expected", "valid", "invalid", "status"),
    [
        ("/api/v1/links", "post", CREATE_LINK_SCHEMA, {"long_url": "https://example.com"}, {"extra": 1}, "201"),
        ("/api/v1/links/{link_id}", "patch", UPDATE_LINK_SCHEMA, {"deleted": True}, {"deleted": 1}, "200"),
        ("/api/v1/organizations", "post", CREATE_ORGANIZATION_SCHEMA, {"name": "Org", "owner_netid": "a"}, {}, "201"),
        (
            "/api/v1/tracking-pixels",
            "post",
            CREATE_TRACKING_PIXEL_SCHEMA,
            {},
            {"tracking_pixel_extension": ".jpg"},
            "201",
        ),
    ],
)
def test_public_body_schema_matches_runtime_validation(db, path, method, expected, valid, invalid, status):
    operation = create_app(db.settings).openapi()["paths"][path][method]
    request_body = operation["requestBody"]
    schema = request_body["content"]["application/json"]["schema"]
    assert request_body["required"] is True
    assert schema == expected
    jsonschema.validate(valid, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid, schema)
    assert status in operation["responses"]


def test_public_read_parameters_and_qr_media_type(db):
    paths = create_app(db.settings).openapi()["paths"]
    user_operation = paths["/api/v1/users"]["get"]
    assert {parameter["name"] for parameter in user_operation["parameters"]} == {"roles", "filter"}
    qr = paths["/api/v1/links/{link_id}/qrcode"]["get"]["responses"]["200"]["content"]
    assert qr == {"image/png": {"schema": {"type": "string", "format": "binary"}}}
    visit = paths["/api/v1/links/{org_id}/{link_id}/visits"]["post"]["requestBody"]
    assert visit["required"] is False
    schema = visit["content"]["application/json"]["schema"]
    for valid in ({}, None, {"mid": ["one", "two"], "uid": "user"}):
        jsonschema.validate(valid, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"mid": 42}, schema)


def test_public_error_and_retry_responses_are_documented(db):
    paths = create_app(db.settings).openapi()["paths"]
    link_responses = paths["/api/v1/links/{link_id}"]["get"]["responses"]
    assert set(link_responses["404"]["content"]) == {"application/json", "text/html"}
    assert "409" in paths["/api/v1/organizations"]["post"]["responses"]
    for status in ("429", "503"):
        assert "Retry-After" in link_responses[status]["headers"]
    assert "413" in link_responses


@pytest.mark.parametrize(
    ("path", "expected", "status"),
    [
        ("/api/core/search", SEARCH_SCHEMA, "200"),
        ("/api/core/search/org", SEARCH_ORG_SCHEMA, "200"),
        ("/api/core/link/acl_bulk", MODIFY_BULK_ACL_SCHEMA, "204"),
        ("/api/core/link/transfer_bulk", TRANSFER_BULK_SCHEMA, "204"),
        ("/api/core/link/delete_bulk", BULK_DELETE_SCHEMA, "204"),
    ],
)
def test_core_body_schema_matches_runtime_validation(db, path, expected, status):
    operation = create_app(db.settings).openapi()["paths"][path]["post"]
    assert operation["security"] == [{"SessionCookie": []}]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == expected
    assert status in operation["responses"]


def test_link_patch_embeds_owner_schema_without_unresolved_references(db):
    operation = create_app(db.settings).openapi()["paths"]["/api/core/link/{link_id}"]["patch"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    jsonschema.validate({"owner": {"type": "org", "_id": "665300000000000000000001"}}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"owner": {"type": "invalid", "_id": "id"}}, schema)
    assert operation["security"] == [{"SessionCookie": []}]
    assert "204" in operation["responses"]


@pytest.mark.parametrize(
    ("path", "method", "expected"),
    [
        ("/api/core/org", "post", CREATE_ORG_SCHEMA),
        ("/api/core/org/list", "post", LIST_ORGS_SCHEMA),
        ("/api/core/org/validate_netid", "post", VALIDATE_NETID_SCHEMA),
        ("/api/core/org/{org_id}/member/{member_netid}", "patch", MODIFY_ORG_MEMBER_SCHEMA),
    ],
)
def test_org_operations_use_existing_request_schemas(db, path, method, expected):
    operation = create_app(db.settings).openapi()["paths"][path][method]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == expected
    assert operation["security"] == [{"SessionCookie": []}]
    assert "400" in operation["responses"]
    assert "422" not in operation["responses"]


def test_user_list_request_documents_media_type_and_inlined_operations(db):
    operation = create_app(db.settings).openapi()["paths"]["/api/core/user/all"]["post"]
    schema = operation["requestBody"]["content"]["application/json"]["schema"]
    jsonschema.validate({"operations": [{"type": "sort", "field": "netid"}]}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"operations": [1]}, schema)
    assert "415" in operation["responses"]
    assert operation["security"] == [{"SessionCookie": []}]


@pytest.mark.parametrize(
    ("path", "method", "expected"),
    [
        ("/api/core/admin/stats/overview", "post", OVERVIEW_STATS_SCHEMA),
        ("/api/core/role/{role_name}/entity/{entity}", "put", PUT_ROLE_ENTITY_SCHEMA),
    ],
)
def test_admin_body_schemas(db, path, method, expected):
    operation = create_app(db.settings).openapi()["paths"][path][method]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == expected
    assert operation["security"] == [{"SessionCookie": []}]


def test_blocklist_mutations_document_concurrent_update_conflict(db):
    operations = create_app(db.settings).openapi()["paths"]["/api/core/role/{role_name}/entity/{entity}"]
    for method in ("put", "delete"):
        assert "409" in operations[method]["responses"]


@pytest.mark.parametrize("testing", [False, True])
def test_link_create_schema_uses_active_testing_mode(db, testing):
    settings = db.settings.model_copy(update={"testing": testing})
    operation = create_app(settings).openapi()["paths"]["/api/core/link"]["post"]
    assert operation["requestBody"]["content"]["application/json"]["schema"] == creation_schema(testing)
    assert "x-shrunk-testing-request-body" not in operation
    assert "201" in operation["responses"]


def test_every_registered_api_method_has_an_operation(db):
    app = create_app(db.settings)
    paths = app.openapi()["paths"]
    for route in app.state.contract_routes:
        if route.path_format.startswith(("/api/core/", "/api/v1/")) and route.include_in_schema:
            for method in route.methods:
                assert method.lower() in paths[route.path_format], (route.path_format, method)


@pytest.mark.parametrize("action", ["accept", "deny"])
def test_access_request_confirmation_documents_form_and_html(db, action):
    paths = create_app(db.settings).openapi()["paths"]
    operations = paths[f"/api/core/access_request/{{token}}/{action}"]
    assert operations["get"]["responses"]["200"]["content"] == {"text/html": {"schema": {"type": "string"}}}
    post = operations["post"]
    form = post["requestBody"]["content"]["application/x-www-form-urlencoded"]["schema"]
    jsonschema.validate({"csrf": "token"}, form)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({}, form)
    assert post["security"] == [{"SessionCookie": []}]


def test_session_security_matches_protected_and_anonymous_routes(db):
    paths = create_app(db.settings).openapi()["paths"]
    for path, method in [
        ("/api/core/org/{org_id}", "get"),
        ("/api/core/link/{link_id}/visits", "get"),
        ("/api/core/security/pending_links", "get"),
        ("/api/core/user/{user}", "get"),
    ]:
        assert paths[path][method]["security"] == [{"SessionCookie": []}]
        assert "security" not in paths[path]["options"]
    for path in ("/api/core/health", "/api/core/user/info", "/api/core/t/{tracking_pixel}"):
        assert "security" not in paths[path]["get"]


def test_core_downloads_and_empty_responses(db):
    paths = create_app(db.settings).openapi()["paths"]
    assert set(paths["/api/core/link/{link_id}/visits"]["get"]["responses"]["200"]["content"]) == {"text/csv"}
    pixel = paths["/api/core/t/{tracking_pixel}"]["get"]
    assert set(pixel["responses"]["200"]["content"]) == {"image/gif", "image/png"}
    assert {item["name"] for item in pixel["parameters"]} == {"tracking_pixel", "mid", "uid"}
    assert "304" in pixel["responses"]
    for path, method in [
        ("/api/core/link/{link_id}", "delete"),
        ("/api/core/org/{org_id}", "delete"),
        ("/api/core/org/{org_id}/member/{member_netid}", "put"),
        ("/api/core/role/{role_name}/entity/{entity}", "delete"),
    ]:
        assert "204" in paths[path][method]["responses"]
    assert "201" in paths["/api/core/org/access_token"]["post"]["responses"]


def test_generated_contract_is_structurally_valid_and_references_resolve(db):
    schema = create_app(db.settings).openapi()
    OpenAPI.model_validate(schema)

    def check(value):
        if isinstance(value, list):
            for item in value:
                check(item)
        elif isinstance(value, dict):
            ref = value.get("$ref")
            if ref is not None:
                assert ref.startswith("#/")
                target = schema
                for token in ref[2:].split("/"):
                    target = target[token.replace("~1", "/").replace("~0", "~")]
            for item in value.values():
                check(item)

    check(schema)


def test_core_query_parameters_are_documented(db):
    paths = create_app(db.settings).openapi()["paths"]
    for path, expected in [
        ("/api/core/link/{link_id}/stats", {"link_id", "source"}),
        ("/api/core/link/{link_id}/stats/browser", {"link_id", "source"}),
        ("/api/core/link/{link_id}/stats/geoip", {"link_id", "source"}),
        ("/api/core/link/{link_id}/stats/visits", {"link_id", "source", "start_date", "end_date"}),
    ]:
        assert {item["name"] for item in paths[path]["get"]["parameters"]} == expected


def test_core_link_creation_documents_413_and_counts_are_integers(db):
    schema = create_app(db.settings).openapi()
    assert "413" in schema["paths"]["/api/core/link"]["post"]["responses"]
    counts = schema["components"]["schemas"]["LinkVisitCounts"]
    assert {counts["properties"][key]["type"] for key in ("total_visits", "unique_visits")} == {"integer"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"total_visits": "3", "unique_visits": 1}, counts)
