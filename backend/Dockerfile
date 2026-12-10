FROM python:3.14.10-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS outlook-assets
# Every replica serves the same existing add-in without downloading files at startup.
ADD https://github.com/oss/shrunk-outlook-addin/releases/download/v1.2.6/shrunk-prod-dist.zip /tmp/outlook.zip
RUN echo "b866b3d11f7a05c0b37a72a2a417dd2812f236b9ece7c65373c0873ddfecdeb1  /tmp/outlook.zip" | sha256sum -c - \
    && python -m zipfile -e /tmp/outlook.zip /tmp/outlook

FROM python:3.14.10-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604 AS runtime-base
WORKDIR /usr/shrunk/backend
ENV PATH="/usr/shrunk/backend/.venv/bin:$PATH" SHRUNK_SEED_DATABASE=0
RUN apt-get update && apt-get install -y --no-install-recommends libldap2 libsasl2-2 libpcre2-8-0 && rm -rf /var/lib/apt/lists/*
COPY --from=outlook-assets /tmp/outlook/shrunk-prod-dist/ /var/www/outlook/prod/
EXPOSE 3050
ENTRYPOINT ["./entrypoint.sh"]

FROM runtime-base AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libldap2-dev libsasl2-dev libpcre2-dev && rm -rf /var/lib/apt/lists/*
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY shrunk ./shrunk
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

FROM builder AS development
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked
COPY . .
COPY GeoLite2-City.mmdb /usr/share/GeoIP/GeoLite2-City.mmdb

FROM runtime-base AS production
COPY --from=builder /usr/shrunk/backend/.venv ./.venv
COPY shrunk ./shrunk
COPY scripts ./scripts
COPY docs ./docs
COPY mkdocs.yml entrypoint.sh ./
COPY GeoLite2-City.mmdb /usr/share/GeoIP/GeoLite2-City.mmdb
