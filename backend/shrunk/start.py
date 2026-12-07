"""Migrate once, optionally seed, then serve the file-configured ASGI application."""

import argparse
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI
import uvicorn

from shrunk.migrate import run_migrations
from shrunk.settings import DEFAULT_CONFIG_FILE, load_settings


def arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", help="Backend dotenv file (default: backend/.env)")
    return parser.parse_args()


def worker_app() -> FastAPI:
    # Uvicorn imports this factory in each spawned worker and reload process.
    from shrunk.app import create_app

    return create_app(load_settings(arguments().config))


def main() -> None:
    args = arguments()
    settings = load_settings(args.config)
    settings.validate_startup()
    run_migrations(settings)
    if settings.seed_database:
        subprocess.run(
            [
                sys.executable,
                str(Path(__file__).parents[1] / "scripts/seed_data.py"),
                "--config",
                str(args.config or DEFAULT_CONFIG_FILE),
            ],
            check=True,
        )
    uvicorn.run(
        "shrunk.start:worker_app",
        factory=True,
        host="0.0.0.0",
        port=3050,
        workers=1 if settings.debug else 4,
        reload=settings.debug,
        reload_dirs=[str(Path(__file__).parent)] if settings.debug else None,
        proxy_headers=True,
        access_log=False,
        forwarded_allow_ips=settings.trusted_proxies(),
    )


if __name__ == "__main__":
    main()
