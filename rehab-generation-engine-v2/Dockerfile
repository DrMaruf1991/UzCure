# The assembled API image (host backend + this engine, host-integration/assemble.sh).
#
# REPRODUCIBLE BY CONSTRUCTION (external audit R11, 2026-10-09). Every build input is pinned and
# reviewed in this repository; none is resolved at build time:
#   * the base image by digest (the base the deployed e6fb709-d46ba5a image was built from);
#   * Debian packages from one snapshot.debian.org timestamp, and the build FAILS unless the
#     installed set equals host-integration/apt-packages.lock (measured in the deployed image);
#   * Python packages ONLY from requirements.lock: exact versions, sha256 hashes, wheels only,
#     no dependency resolution (--no-deps), then `pip check`;
#   * pip itself from host-integration/installer.lock, rather than the inherited base installer;
#   * the o200k_base vocabulary from the committed data/tiktoken-cache (no download), proven by
#     running the runtime verification with no network.
# The engine owns this file: it is laid over the host Dockerfile by assemble.sh. A release
# records these inputs and the built image id in RELEASE-MANIFEST (host-integration/release_manifest.py).
FROM python:3.12-slim@sha256:dddfd7e07f9d15aeeca61529320492139d21cac7f0070c00609243e51e4e0016

ARG DEBIAN_SNAPSHOT=20261001T230000Z
# Deterministic bytes: Python writes hash-checked .pyc files (no build-time mtime inside them) and
# BuildKit can clamp file times to it (--output ...,rewrite-timestamp=true, host-integration/build_release.sh).
# The default is the Debian snapshot moment (2026-10-01T23:00:00Z).
ARG SOURCE_DATE_EPOCH=1790895600

COPY host-integration/apt-packages.lock /tmp/apt-packages.lock
RUN set -eu; \
    sed -i -e "s#^URIs: http://deb.debian.org/debian-security\$#URIs: http://snapshot.debian.org/archive/debian-security/${DEBIAN_SNAPSHOT}#" \
           -e "s#^URIs: http://deb.debian.org/debian\$#URIs: http://snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}#" \
           /etc/apt/sources.list.d/debian.sources; \
    grep -q "snapshot.debian.org/archive/debian/${DEBIAN_SNAPSHOT}" /etc/apt/sources.list.d/debian.sources; \
    apt-get -o Acquire::Check-Valid-Until=false update; \
    apt-get install -y --no-install-recommends tesseract-ocr; \
    dpkg-query -W -f='${Package}=${Version}\n' | sort > /tmp/apt-installed; \
    grep -v '^#' /tmp/apt-packages.lock | diff -u - /tmp/apt-installed; \
    rm -rf /var/lib/apt/lists/* /tmp/apt-installed /tmp/apt-packages.lock \
           /var/log/apt/* /var/log/dpkg.log /var/cache/ldconfig/aux-cache /var/cache/fontconfig/*

WORKDIR /app

COPY host-integration/installer.lock /tmp/installer.lock
COPY requirements.lock .
RUN python -m pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r /tmp/installer.lock \
 && python -m pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r requirements.lock \
 && python -m pip check \
 && rm /tmp/installer.lock

COPY . .

# The committed vocabulary (data/tiktoken-cache/<sha1 of its URL>), the same file the tests read.
ENV TIKTOKEN_CACHE_DIR=/app/data/tiktoken-cache

# Test the installed runtime, not the developer environment, with no network: a missing schema
# validator or vocabulary fails image construction before a paid clinical request exists.
RUN --network=none python scripts/verify_clinical_runtime.py

# Non-root runtime user owning /app (every runtime write is under /app or /tmp); HOME pinned to /app.
RUN useradd --uid 10001 --no-create-home --home-dir /app --shell /usr/sbin/nologin appuser \
 && chown -R appuser:appuser /app
USER appuser
ENV HOME=/app

# Build provenance, declared last so a new commit invalidates only this layer.
ARG GIT_COMMIT_SHA=unknown
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}
LABEL org.opencontainers.image.revision=${GIT_COMMIT_SHA}

EXPOSE 8000

CMD ["bash", "start.sh"]
