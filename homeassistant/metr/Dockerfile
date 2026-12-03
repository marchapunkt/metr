# METR as a Home Assistant add-on: one container with PostgreSQL/TimescaleDB, collector and app.
# The Supervisor builds it on the Home Assistant machine (amd64 or aarch64). Base: TimescaleDB (Alpine), pinned by digest
# like the Compose package (index for both architectures). The application comes from the published image of the
# same version: BUILD_VERSION is the add-on version from config.yaml (same number, without "v").
ARG METR_IMAGE=ghcr.io/marchapunkt/metr
ARG BUILD_VERSION=0.1.2
FROM ${METR_IMAGE}:${BUILD_VERSION} AS metr

FROM timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c
ARG BUILD_VERSION
ARG BUILD_ARCH
# Application and built UI from the application image; Python packages rebuilt for Alpine (musl).
# psycopg without [binary]: uses the libpq of the PostgreSQL in the image (no musl wheels needed).
COPY --from=metr /srv/app /srv/app
COPY --from=metr /srv/web/dist /srv/web/dist
COPY --from=metr /srv/requirements.txt /srv/requirements.txt
RUN sed -e 's/^psycopg\[binary\]/psycopg/' -e '/^pytest/d' -e '/^pyyaml/d' /srv/requirements.txt > /tmp/req.txt \
    && python3 -m venv /opt/metr \
    && /opt/metr/bin/pip install --no-cache-dir -r /tmp/req.txt \
    && rm -f /tmp/req.txt \
    && adduser -D -H -u 10010 mqttstat
COPY run.sh /run.sh
RUN chmod 755 /run.sh
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 METR_BUILD_VERSION=${BUILD_VERSION} PGDATA=/data/postgres
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="addon" io.hass.arch="${BUILD_ARCH}" \
      org.opencontainers.image.title="METR Home Assistant add-on" \
      org.opencontainers.image.source="https://github.com/marchapunkt/metr"
# Healthy as long as the app answers (login status is readable without a session). Replaces the old watchdog.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD ["/opt/metr/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/api/login', timeout=4)"]
ENTRYPOINT []
CMD ["/run.sh"]
