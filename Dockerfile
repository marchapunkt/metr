# Two images from one file:
#   Target "app" (default): app, collector and backup   docker build --build-arg VERSION=1.2.3 .
#   Target "updater": small service for the update button   docker build --target updater .
# VERSION (semver) appears in the UI and is used for the update check.

# Stage 1: build the UI (a fresh clone never has web/dist; the folder is gitignored)
FROM --platform=$BUILDPLATFORM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
# copy selectively (no local node_modules/dist from the build context)
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/dev ./dev
COPY web/src ./src
RUN npm run build

# Docker CLI with Compose plugin for the updater (static binaries, for amd64 and arm64)
FROM docker:28-cli AS dockercli

FROM python:3.13-slim AS updater
ARG VERSION=0.0.0-dev
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY updater/updater.py /srv/updater.py
ENV PYTHONUNBUFFERED=1 METR_BUILD_VERSION=${VERSION}
# runs as root: the Docker socket requires it (security model: README, section Update)
CMD ["python", "/srv/updater.py"]

FROM python:3.13-slim AS app
ARG VERSION=0.0.0-dev
LABEL org.opencontainers.image.description="Records MQTT and HTTP values, statistics, dashboards, MCP for agents" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"
WORKDIR /srv
# pg_dump for the backup (same major version as the database: PostgreSQL 17)
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# built UI from stage 1; main.py mounts /srv/web/dist only if it exists
COPY --from=web /web/dist ./web/dist
RUN useradd --system --uid 10010 mqttstat \
    && mkdir /backup && chown 10010:10010 /backup   # a new named volume takes this owner (backups on Windows)
ENV PYTHONUNBUFFERED=1 METR_BUILD_VERSION=${VERSION}
USER 10010
EXPOSE 8095
CMD ["python", "-m", "app.start"]
