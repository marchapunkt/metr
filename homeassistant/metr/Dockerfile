# METR als Home-Assistant-Add-on: ein Container mit PostgreSQL/TimescaleDB, Collector und App.
# Der Supervisor baut es auf dem Home-Assistant-Rechner (amd64 oder aarch64). Basis: TimescaleDB (Alpine), per Digest
# gepinnt wie im Compose-Paket (Index für beide Architekturen). Die Anwendung kommt aus dem veröffentlichten Image
# gleicher Version: BUILD_VERSION ist die Add-on-Version aus config.yaml (gleiche Nummer, ohne "v").
ARG METR_IMAGE=ghcr.io/marchapunkt/metr
ARG BUILD_VERSION=0.1.0
FROM ${METR_IMAGE}:${BUILD_VERSION} AS metr

FROM timescale/timescaledb:2.32.1-pg17@sha256:2f5e6969faa5cd7f4b075d65f124e30dc50d456b7b807e5c1acd9d51ba7df51c
ARG BUILD_VERSION
ARG BUILD_ARCH
# Anwendung und gebaute Oberfläche aus dem Anwendungs-Image; Python-Pakete neu für Alpine (musl).
# psycopg ohne [binary]: nutzt die libpq des PostgreSQL im Image (keine musl-Wheels nötig).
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
ENV PYTHONUNBUFFERED=1 MQTT_STATISTIK_VERSION=${BUILD_VERSION} PGDATA=/data/postgres
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="addon" io.hass.arch="${BUILD_ARCH}" \
      org.opencontainers.image.title="METR Home Assistant add-on" \
      org.opencontainers.image.source="https://github.com/marchapunkt/metr"
# Gesund, solange die App antwortet (Anmeldestatus ist ohne Sitzung lesbar). Ersetzt den alten watchdog.
HEALTHCHECK --interval=30s --timeout=5s --start-period=180s --retries=3 \
  CMD ["/opt/metr/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8095/api/anmeldung', timeout=4)"]
ENTRYPOINT []
CMD ["/run.sh"]
