#!/usr/bin/env python3
"""Provision CI files; the backend itself never reads process configuration."""

import argparse
from pathlib import Path

from dotenv import dotenv_values, set_key

BACKEND = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=["test", "accessibility"], default="test")
    parser.add_argument("--output", type=Path, default=BACKEND / ".env")
    parser.add_argument("--safe-browsing-key", default="")
    parser.add_argument("--db-host", default="mongo")
    parser.add_argument("--db-port", default="27017")
    parser.add_argument("--db-name", default="shrunk_test")
    parser.add_argument("--replica-set", default="rs0")
    parser.add_argument("--geolite-path")
    parser.add_argument("--public-origin")
    parser.add_argument("--serve", action="store_true")
    args = parser.parse_args()
    values = dotenv_values(BACKEND / ".env.example", interpolate=False)
    values.update(
        SHRUNK_DB_HOST=args.db_host,
        SHRUNK_DB_PORT=args.db_port,
        SHRUNK_DB_NAME=args.db_name,
        SHRUNK_REPLICA_SET_NAME=args.replica_set,
        SHRUNK_ENV="development",
        # Virtual hosts exercised by redirect and public API fixtures.
        SHRUNK_ALLOWED_HOSTS="testserver,localhost,127.0.0.1,public.example,go.rutgers.edu,shrunk.rutgers.edu,custom.example.test,wrong.example.test",
        SHRUNK_PUBLIC_ORIGIN=args.public_origin or "http://localhost",
        SESSION_COOKIE_SECURE="0",
        SHRUNK_RATE_LIMIT_MULTIPLIER="10000",
        SHRUNK_SECRET_KEY="isolated-test-session-key-not-for-production",
        SHRUNK_DEV_LOGINS="1",
        SHRUNK_TESTING="1",
        SHRUNK_GOOGLE_SAFEBROWSE_ENABLED="1",
        SHRUNK_GOOGLE_SAFEBROWSE_API_KEY=args.safe_browsing_key,
        SHRUNK_TRACKING_PIXELS_ENABLED="1",
        SHRUNK_MOTD="This is a test value for MOTD.",
        SHRUNK_DEBUG="0",
    )
    if args.geolite_path:
        values["SHRUNK_GEOLITE_PATH"] = args.geolite_path
    if args.public_origin:
        values["SHRUNK_PUBLIC_ORIGIN"] = args.public_origin
    if args.profile == "accessibility":
        values.update(
            SHRUNK_SEED_DATABASE="1",
            SHRUNK_TESTING="0",
            SHRUNK_GOOGLE_SAFEBROWSE_ENABLED="0",
            SHRUNK_PUBLIC_ORIGIN=args.public_origin or "http://frontend:4343",
            SHRUNK_ALLOWED_HOSTS="backend,localhost,127.0.0.1",
            SHRUNK_RATE_LIMIT_MULTIPLIER="10000",
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("")
    args.output.chmod(0o600)
    for key, value in values.items():
        set_key(str(args.output), key, value or "", quote_mode="always")
    if args.serve:
        import sys
        from shrunk.start import main as start

        sys.argv = ["shrunk.start", "--config", str(args.output)]
        start()


if __name__ == "__main__":
    main()
