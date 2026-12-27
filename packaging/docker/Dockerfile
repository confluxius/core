# The confluxius image: the wheel of tools/build_release.py in a venv.
# Build from the root of the repository, after `python tools/build_release.py --only wheel --out dist`:
#   docker build -f packaging/docker/Dockerfile .
# The digest is that of the index for all platforms. Before a release take the present one, for the
# fixes of Debian and Python: docker buildx imagetools inspect python:3.13-slim
FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f

ARG VERSION=0.0.0
LABEL org.opencontainers.image.title=confluxius \
      org.opencontainers.image.description="Lokales Energiemanagement: Wechselrichter, Zähler, Batterie und Shelly lokal auslesen, schalten und automatisieren" \
      org.opencontainers.image.source=https://github.com/confluxius/core \
      org.opencontainers.image.url=https://www.confluxius.com/ \
      org.opencontainers.image.licenses=LGPL-3.0-or-later \
      org.opencontainers.image.version=$VERSION

# setpriv for the start script (its own package in newer Debian releases), the SSH client for
# the SFTP copy of the backups
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client \
       $(apt-cache show setpriv > /dev/null 2>&1 && echo setpriv) \
    && rm -rf /var/lib/apt/lists/* \
    && command -v setpriv \
    && useradd --system --uid 1000 --user-group --no-create-home --shell /usr/sbin/nologin confluxius

COPY packaging/linux/requirements.txt dist/*.whl /tmp/install/
RUN python -m venv /opt/confluxius/venv \
    && /opt/confluxius/venv/bin/pip install --no-cache-dir --disable-pip-version-check \
       --require-hashes --requirement /tmp/install/requirements.txt \
    && /opt/confluxius/venv/bin/pip install --no-cache-dir --disable-pip-version-check \
       --no-deps /tmp/install/*.whl \
    && /opt/confluxius/venv/bin/pip check \
    && rm -rf /tmp/install \
    && mkdir -p /config /data /backups \
    && chown confluxius:confluxius /config /data /backups \
    && chmod 750 /config /data /backups

COPY packaging/docker/entrypoint.sh /usr/local/bin/confluxius-entrypoint

ENV CONFLUXIUS_CONTAINER=1 \
    CONFLUXIUS_CONFIG_DIR=/config \
    CONFLUXIUS_DATA_DIR=/data \
    CONFLUXIUS_BACKUP_DIR=/backups \
    HOME=/data \
    PYTHONUNBUFFERED=1

VOLUME ["/config", "/data", "/backups"]
EXPOSE 8470

# the page of the UI needs no login, also not while only the setup is served
HEALTHCHECK --interval=30s --timeout=10s --start-period=90s --retries=3 \
  CMD ["/opt/confluxius/venv/bin/python", "-c", "import ssl, sys, urllib.error, urllib.request\ntry:\n    urllib.request.urlopen('https://127.0.0.1:8470/', context=ssl._create_unverified_context(), timeout=5)\nexcept urllib.error.HTTPError as error:\n    sys.exit(error.code >= 500)\nexcept Exception:\n    sys.exit(1)"]

ENTRYPOINT ["/usr/local/bin/confluxius-entrypoint"]
