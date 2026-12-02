# Zwei Images aus einer Datei:
#   Ziel "app" (Standard): App, Collector und Sicherung   docker build --build-arg VERSION=1.2.3 .
#   Ziel "updater": kleiner Dienst für Update per Knopf   docker build --target updater .
# VERSION (Semver) erscheint in der Oberfläche und dient der Update-Prüfung.

# Stufe 1: Oberfläche bauen (ein frischer Klon hat web/dist nie, der Ordner ist gitignoriert)
FROM --platform=$BUILDPLATFORM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
# gezielt kopieren (kein lokales node_modules/dist aus dem Kontext)
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/dev ./dev
COPY web/src ./src
RUN npm run build

# Docker-CLI mit Compose-Plugin für den Updater (statische Programme, für amd64 und arm64)
FROM docker:27-cli AS dockercli

FROM python:3.13-slim AS updater
ARG VERSION=0.0.0-dev
COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=dockercli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
COPY updater/updater.py /srv/updater.py
ENV PYTHONUNBUFFERED=1 METR_BUILD_VERSION=${VERSION}
# läuft als root: der Docker-Socket verlangt es (Sicherheitsmodell: README, Abschnitt Update)
CMD ["python", "/srv/updater.py"]

FROM python:3.13-slim AS app
ARG VERSION=0.0.0-dev
LABEL org.opencontainers.image.description="Records MQTT and HTTP values, statistics, dashboards, MCP for agents" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="${VERSION}"
WORKDIR /srv
# pg_dump für die Sicherung (gleiche Hauptversion wie die Datenbank: PostgreSQL 17)
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
# gebaute Oberfläche aus Stufe 1; main.py hängt /srv/web/dist nur ein, wenn es existiert
COPY --from=web /web/dist ./web/dist
RUN useradd --system --uid 10010 mqttstat \
    && mkdir /sicherung && chown 10010:10010 /sicherung   # a new named volume takes this owner (backups on Windows)
ENV PYTHONUNBUFFERED=1 METR_BUILD_VERSION=${VERSION}
USER 10010
EXPOSE 8095
CMD ["python", "-m", "app.start"]
