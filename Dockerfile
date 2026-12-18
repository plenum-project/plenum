# syntax=docker/dockerfile:1
#
# The image behind `docker compose up` (compose.yaml, docs/docker.md): Plenum
# with its web app built in, for a first look. A host that runs Plenum for
# real is installed as docs/deploy.md and docs/runbook.md say.
#
# The web app and the wheel are built once, on the machine doing the build;
# only the last stage is made for each kind of processor.

FROM --platform=$BUILDPLATFORM node:22-slim AS ui
WORKDIR /src/ui
COPY ui/package.json ui/package-lock.json ./
RUN npm ci
COPY ui/ ./
# vite writes the build into ../src/plenum/ui_dist
RUN mkdir -p /src/src/plenum && npm run build

FROM --platform=$BUILDPLATFORM python:3.12-slim AS wheel
WORKDIR /src
RUN pip install --no-cache-dir build
COPY pyproject.toml README.md LICENSE ./
COPY src/ src/
COPY --from=ui /src/src/plenum/ui_dist/ src/plenum/ui_dist/
RUN python -m build --wheel --outdir /dist

FROM python:3.12-slim
LABEL org.opencontainers.image.title="Plenum GDF" \
      org.opencontainers.image.description="Plenum with its web app, for a first look with docker compose" \
      org.opencontainers.image.source="https://github.com/plenum-project/plenum" \
      org.opencontainers.image.licenses="Apache-2.0"

# pg_dump and pg_restore, which Settings > Backup runs
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/*

COPY --from=wheel /dist/ /tmp/dist/
# constraints.txt: the library versions this release was tested with
COPY constraints.txt /tmp/dist/
RUN pip install --no-cache-dir -c /tmp/dist/constraints.txt "$(ls /tmp/dist/plenum-*.whl)[brick,s223,xlsx]" \
 && rm -rf /tmp/dist

# Plenum runs as its own user and keeps what it writes (the master key, the
# keys typed on Settings, uploads, backups) in one folder, a volume in compose.yaml
RUN useradd --create-home --uid 10001 plenum \
 && mkdir -p /var/lib/plenum \
 && chown plenum:plenum /var/lib/plenum
ENV PLENUM_MASTER_KEY_FILE=/var/lib/plenum/master.key \
    PLENUM_SECRETS_FILE=/var/lib/plenum/secrets.env \
    PLENUM_UPLOAD_DIR=/var/lib/plenum/uploads \
    PLENUM_BACKUP_DIR=/var/lib/plenum/backups \
    PLENUM_BROKER_DIR=/var/lib/plenum/broker \
    PYTHONUNBUFFERED=1

COPY docker/entrypoint.sh /usr/local/bin/plenum-entrypoint
COPY docker/sample-values.sh /usr/local/bin/plenum-sample-values
RUN chmod 0755 /usr/local/bin/plenum-entrypoint /usr/local/bin/plenum-sample-values

USER plenum
WORKDIR /var/lib/plenum
VOLUME /var/lib/plenum
EXPOSE 8420
ENTRYPOINT ["plenum-entrypoint"]
