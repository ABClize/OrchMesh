FROM node:24.24.0-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS node
RUN --mount=type=cache,target=/root/.npm npm install --global npm@12.2.0 --no-audit --no-fund

FROM node AS web
WORKDIR /web
COPY apps/web/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund
COPY apps/web/ ./
RUN npm run build

FROM node AS skills
WORKDIR /skills
COPY tools/skill-import/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS python
WORKDIR /opt/orchmesh/apps/server
ENV PATH="/opt/orchmesh/apps/server/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp

FROM python AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never HOME=/root
COPY apps/server/pyproject.toml apps/server/uv.lock apps/server/.python-version ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
# Keep the repository layout used by config.ROOT and the FastAPI launcher.
COPY apps/server/src/ src/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev

FROM python AS runner
COPY --from=docker:29.10.2-cli@sha256:cc8dfc3346c62e18fef4a763004e6a4a09edbe23c2796b5a531bc416fea27439 /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dependencies /opt/orchmesh/apps/server/ ./
USER 1000:1000
CMD ["orchmesh", "sandbox-runner"]

FROM python AS app
RUN apt-get update && apt-get install -y --no-install-recommends git libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=skills /skills/node_modules/ /opt/orchmesh/tools/skill-import/node_modules/
COPY --from=web /web/dist/ /opt/orchmesh/apps/web/dist/
COPY --from=dependencies /opt/orchmesh/apps/server/ ./
COPY apps/server/alembic.ini ./
COPY apps/server/migrations/ migrations/
USER 1000:1000
CMD ["orchmesh", "run"]
