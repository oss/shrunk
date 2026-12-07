#!/usr/bin/env python3
"""Export the current production-shaped API schema for CI review."""

import argparse
import json
from pathlib import Path

from fastapi.openapi.models import OpenAPI

from shrunk.app import create_app
from shrunk.settings import load_settings


def validate_references(schema: dict) -> None:
    def check(value: object) -> None:
        if isinstance(value, list):
            for item in value:
                check(item)
        elif isinstance(value, dict):
            if "$ref" in value:
                ref = value["$ref"]
                if not isinstance(ref, str) or not ref.startswith("#/"):
                    raise ValueError(f"Unsupported OpenAPI reference: {ref}")
                target = schema
                try:
                    for part in ref[2:].split("/"):
                        target = target[part.replace("~1", "/").replace("~0", "~")]
                except (KeyError, TypeError) as error:
                    raise ValueError(f"Unresolved OpenAPI reference: {ref}") from error
            for item in value.values():
                check(item)

    check(schema)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    settings = load_settings(args.config).model_copy(update={"testing": False, "dev_logins": False})
    app = create_app(settings)
    schema = app.openapi()
    OpenAPI.model_validate(schema)
    validate_references(schema)
    operation_ids = set()
    for route in app.state.contract_routes:
        if route.path_format.startswith(("/api/core/", "/api/v1/")):
            for method in route.methods:
                if method.lower() not in schema["paths"].get(route.path_format, {}):
                    raise ValueError(f"Missing OpenAPI operation: {method} {route.path_format}")
    for path, item in schema["paths"].items():
        for method, operation in item.items():
            if method in {"get", "put", "post", "delete", "options", "head", "patch", "trace"}:
                operation_id = operation.get("operationId")
                if not operation_id or operation_id in operation_ids:
                    raise ValueError(f"Missing or duplicate OpenAPI operation ID: {method.upper()} {path}")
                operation_ids.add(operation_id)
    args.output.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
