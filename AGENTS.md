Shrunk is Rutgers University's URL shortener (go.rutgers.edu): a FastAPI + MongoDB backend (`backend/`), a React/TypeScript/Vite frontend (`frontend/`), and Apache httpd + Shibboleth (`shib-sp/`) in front for SSO in production.

## Commands

### Running the stack
```sh
cp backend/.env.example development.env   # first time only
docker-compose up                          # app at http://localhost:4343
```
Compose starts the backend (Uvicorn on :3050), the Vite dev server (:3000), and a 3-node Mongo replica set (`mongodb0..2`, built from `database/`). For local dev logins set `SHRUNK_ENV=development` and `SHRUNK_DEV_LOGINS=1` in `development.env`; `backend/scripts/seed_data.py` seeds fixture data.

### Backend linting and type checks (run from `backend/`, deps managed by uv, Python >= 3.14)
```sh
uv sync                       # install deps + venv (needed for the lint tools and the pre-commit hook)
uv run ruff format            # format (CI runs `ruff format --check`)
uv run ruff check             # lint
uv run mypy shrunk            # enforced in CI
```

### Backend tests
Tests need a MongoDB replica set (transactions). CI generates a config with `scripts/write_test_config.py` and runs, from `backend/`:
```sh
uv run python scripts/write_test_config.py --output .env.test --geolite-path "$PWD/GeoLite2-City.mmdb"
TZ=UTC uv run pytest tests --config .env.test --offline-integrations -m "not http and not slow"  # in-process
TZ=UTC uv run pytest tests --config .env.test --offline-integrations -m "http and not slow"      # real HTTP
TZ=UTC uv run pytest tests -m "not mongo and not slow"                                          # no services
```
All tests live in `backend/tests/<feature>/`; real-HTTP files share the feature folder (suffix `_http` where a name would clash). Markers follow the fixtures a test uses: `http` (`config_file`/`base_url`, a server process) and `mongo` (`db`/`database`, or `http`). An explicit `-m` replaces the default `not slow`, so keep it in the expression. The Mongo-backed fixtures wipe the configured database and require its name to end in `_test`. To run everything in containers instead, see the Docker Compose instructions in `README.md` (`docker-compose.tests.yml`).

### Frontend (run from `frontend/`)
```sh
npm run dev | build | type-check | lint | lint-fix
npx prettier --write .        # CI runs `npx prettier --check .`
```

## Git workflow
- The default branch is `master`. Releases happen on version branches named like `v3.2.0`.
- Feature and fix branches merge into the current version branch, not `master`. Version branches merge into `master` when a release ships. Target the version branch when opening a merge request.
- Branches created from a GitLab issue are named `<issue#>-<slug>`, e.g. `372-qr-code-creation-via-api`.
- Commit messages must follow Conventional Commits (commitlint), e.g. `feat: ...`, `fix: ...`, `chore: ...`.
- Husky hooks in `frontend/.husky` (installed by `npm install` in `frontend/`) lint and format staged files on commit.

## Architecture rules and gotchas

### Request routing
- In production, httpd (`frontend/httpd/httpd.conf`) serves the built SPA under `/app/` and proxies everything else (the API and short-link redirects) to the backend over HTTP. In dev, `vite.config.ts` does the same proxying to `backend:3050`.
- All browser-facing backend routes go under `/api/core/...`. The public, token-authenticated API is under `/api/v1/...` (`backend/shrunk/api/public_*.py`). Any other path is treated as a short-link alias and resolved by `serve_shortened_links` in `backend/shrunk/api/redirects.py`.

### Backend (`backend/shrunk/`)
- The app is built by `create_app()` in `app.py`. A new router must be included there, and it should use `ContractRoute` (`http.py`) so it appears in the generated OpenAPI contract.
- `api/*.py` routers handle HTTP and validation and read the database from `request.app.state.db`. Reusable queries and transactions belong in the per-domain modules in `client/` (`*_async.py` for the async API). Pydantic models are in `models/`.
- `current_user(request)` (in `api/dependencies.py`) returns the signed-in NetID and rejects anonymous or blacklisted users. Use `current_token(request, permission)` to guard `/api/v1` endpoints and `require_admin` for admin-only routes. Validate JSON bodies with `schema_json(request, Model, SCHEMA)`.
- Raise `ApiProblem(status, error_code, message, fields=...)` (`api_errors.py`) for expected, user-actionable errors. It becomes `{"error": {"code", "message", "fields"}}` for `/api/core` requests.
- Configuration comes entirely from the backend config file read by `Settings` (`settings.py`); environment variables are ignored. Add new settings to `backend/.env.example`.
- Create database clients in the app lifespan, not at import time; Uvicorn runs several worker processes (`start.py`).

### Migrations
`python -m shrunk.migrate` runs on every container start, before the server (`start.py` calls it). To add a migration: `uv run pymongo-migrate generate -m shrunk/migrations "description"`. Then set `dependencies` to the previous migration and make `upgrade(db)` idempotent. Never edit a migration that has already run in a shared environment. Full rules are in `backend/shrunk/migrations/README.md`.

### Frontend (`frontend/src/`)
- UI uses shadcn-style Radix primitives in `Shared/ui/` plus Tailwind v4. `CONTRIBUTE.md` still mentions Ant Design, but the code no longer uses it. Use Tailwind classes rather than new CSS files or inline styles.
- Every backend call goes through `api` in `Shared/Lib/Http.ts` and the per-feature `Api.ts` modules in `Features/`. Request paths must start with `/api/core`.
- Feature flags come from the backend (`App/FeatureFlagsContext.tsx`) and are driven by `SHRUNK_*_ENABLED` settings.
- Primary and secondary buttons use a single verb ("Edit", not "Edit Link").

## Before opening a merge request
Run `/open-mr` (Claude Code). Without it, do the same by hand:
- Run the checks for the side you changed and include the output in the MR: `ruff format --check`, `ruff check` and `mypy shrunk`, the relevant backend tests, and `npm run type-check` and `npm run lint` for frontend changes.
- Run `/code-review` and `/security-review`. Fix each finding, or say in the MR why it doesn't apply.
- Fill in the MR template (Testing, Risk, How to revert) and target the current version branch.
- If the same review finding keeps coming up, fix it at the source: add a rule here or to `REVIEW.md`, a lint rule, or a test.

## Reviewing
When reviewing a change, in a merge request or with `/code-review`, follow @REVIEW.md.
