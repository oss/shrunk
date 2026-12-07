# Shrunk, the URL Shortener for Rutgers University

[Shrunk](https://go.rutgers.edu/) is an open-source full-stack application primarily made to shorten URLs for faculty and professors of Rutgers University. It is written in [Python 3.14](https://www.python.org/) and [TypeScript](https://www.typescriptlang.org/) and uses [MongoDB](https://www.mongodb.com/), [HTTPD](https://httpd.apache.org/), [React](https://react.dev/), and [FastAPI](https://fastapi.tiangolo.com/).

![Preview of Shrunk](./docs/images/home.png)

## Features

- Shorten URLs with a dedicated statistics page
- Create tracking pixels
- Collaborate with multiple links under an organization
- Supports SSO (Single-sign-on)

## Build Instructions

> [!WARNING]  
> Make sure you are connected to an outlet before running Shrunk, it will drain your laptop's battery.

1. Install or update [Docker Desktop](https://docs.docker.com/desktop/) with your Docker Engine being version 27 or newer
2. Create a copy of `.env.example` and name it `development.env`
3. Set `SHRUNK_ENV=development`, `SHRUNK_DEV_LOGINS=1`, `SESSION_COOKIE_SECURE=0`, `SHRUNK_PUBLIC_ORIGIN=http://localhost:3000`, and a nonempty local `SHRUNK_SECRET_KEY` in `development.env`.
4. Start the Docker containers

```
docker-compose up
```

5. Start developing at `http://localhost:3000/app/`

## Local Development

- We use uv as our package manager, install it [here](https://docs.astral.sh/uv/getting-started/installation/#installation-methods)
- Run `uv sync` to install the dependencies, get typing information and set up the venv


Run the backend with `uv run python -m shrunk.start --config /absolute/path/backend.env` from `backend/`. Startup reads the file, runs migrations and optional seeding, then starts Uvicorn on HTTP port 3050. `SHRUNK_DEBUG=1` selects one worker with reload; production uses four workers. Python never reads application settings from process environment variables.

### Configuration

The backend reads exactly one dotenv file (`--config`, or `backend/.env` in the image); it never reads application settings from process environment variables. Use `backend/.env.example` as the template, and restart the backend after changing the file. Startup validates the file before migrations, seeding or serving, and refuses to start on an unsafe production value.

`SHRUNK_ENV=production` is the default. Production requires:

- an HTTPS `SHRUNK_PUBLIC_ORIGIN` (links, QR codes and access-request emails use it, not the request Host), plus any alternate short-link hostnames in `SHRUNK_ALLOWED_HOSTS`;
- `SHRUNK_FORWARDED_ALLOW_IPS` set to the proxy's source IPs or CIDRs (`127.0.0.1` only for a colocated proxy). A wrong value makes every client look like the proxy for rate limits and visit locations;
- a generated `SHRUNK_SECRET_KEY` of at least 32 bytes, and `SHRUNK_SSO_PROXY_SECRET` matching Apache's copy (empty rejects SSO);
- Secure, HttpOnly, SameSite=Lax, host-only session cookies at `/`, dev logins and debug off, and `SHRUNK_RATE_LIMIT_MULTIPLIER=1`.

`SHRUNK_ENV=development` or `SHRUNK_TESTING=1` relaxes these for local and test runs. Sessions last at most eight hours and are not refreshed. API tokens default to 90 days (`SHRUNK_ACCESS_TOKEN_LIFETIME_DAYS=1..90`); the startup migration gives existing tokens without an expiry one year from migration time.

Upgrading a Flask-era file: replace `SHRUNK_DEPLOYMENT_MODE` with `SHRUNK_ENV` and `SHRUNK_ADDITIONAL_PUBLIC_HOSTS` with `SHRUNK_ALLOWED_HOSTS` (hostnames, no ports); remove `SHRUNK_MAX_REQUEST_BYTES`, the `SHRUNK_RATE_LIMIT_*_PER_MINUTE` options, `SHRUNK_RATE_LIMIT_DEVELOPMENT` and `SHRUNK_LDAP_TIMEOUT`; set `SESSION_COOKIE_NAME=shrunk_session`.

**Session reset.** FastAPI ignores the Flask `session` cookie, so every user signs in once after cutover (and again after a rollback to Flask). Browser sessions are also stored in MongoDB: logout, blacklisting and guest-membership removal revoke them, and a cookie without its record needs a fresh login. Changing `SHRUNK_SECRET_KEY` signs everyone out. Access tokens are unaffected.

Production Apache listens on 4343 and forwards HTTP to the backend on 3050. Rollout, rollback and the Kubernetes probes live with the deployment chart: see `apps/shrunk/README.md` in [MaCS/OSS/manifests](https://gitlab.rutgers.edu/MaCS/OSS/manifests/-/tree/master/apps/shrunk).

### Test your code locally

This is completely optional as GitLab CI/CD should also provide you the test results.

Compose builds the backend test image and generates a disposable config inside the container. The config includes a test signing secret and uses the `shrunk_test` database on the MongoDB replica set.

```sh
docker compose -f docker-compose.tests.yml up --build --abort-on-container-exit --exit-code-from backend-test
```

## Contributing

### Formatting

We use [ruff](https://docs.astral.sh/ruff/) for our backend's formatting & linting, while using pylint & ruff for linting in the GitLab CI/CD, you can run this command to make sure your code is up to standards. If you're using Visual Studio Code, it does this automatically.

This command runs the format check (if in venv you can omit `uv run` from the commands)
```
uv run ruff format 
```
This command runs the lint check
```
uv run ruff check 
```

We also use [Prettier](https://prettier.io/) for our frontend's formatting, you can run this command to make sure your code is up to standards. If you're using Visual Studio Code, it does this automatically.

```
npx prettier --write .
```
