FROM python:3.12-slim

# Runtime libs only Р Р†Р вЂљРІР‚Сњ everything installs from manylinux wheels, no compilation.
# tesseract-ocr for pytesseract; libpq5 not needed (psycopg2-BINARY bundles it).
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --only-binary=:all: -r requirements.txt || \
    pip install --no-cache-dir -r requirements.txt

COPY . .

# Bake the o200k_base vocabulary into the image. Without this tiktoken fetches
# it from the network on first use -- inside a clinical request -- and silently
# falls back to the character estimator if that fetch fails. The verify step
# below loads the encoder, so the download happens here, in the build.
ENV TIKTOKEN_CACHE_DIR=/app/.tiktoken

# Test the installed runtime, not the developer environment. A missing schema
# validator must fail image construction before a paid clinical request exists.
RUN python scripts/verify_clinical_runtime.py

# Run as a non-root user (defense-in-depth: contains a container breakout and
# drops root capabilities). Every runtime write is under /app (uploads/,
# logs/audit, app/static/swagger) or the world-writable /tmp, so giving the app
# user ownership of /app covers all of them. HOME is pinned to /app (which it
# owns) so we don't depend on /home, which Azure App Service may mount over.
# Done after COPY so the ownership layer reflects the final tree.
RUN useradd --uid 10001 --no-create-home --home-dir /app --shell /usr/sbin/nologin appuser \
 && chown -R appuser:appuser /app
USER appuser
ENV HOME=/app

# Build provenance. Declared LAST so a new commit SHA invalidates only this trivial
# layer -- putting it above the pip install would rebuild dependencies every commit.
# The deploy workflow passes the same SHA it uses for the image tag, so the value
# reported by /health and the tag on the running image cannot drift apart.
ARG GIT_COMMIT_SHA=unknown
ENV GIT_COMMIT_SHA=${GIT_COMMIT_SHA}
# The registry manifest names its own commit, so sha -> digest is readable
# without trusting a tag (ops/acr_image_inspect.py label).
LABEL org.opencontainers.image.revision=${GIT_COMMIT_SHA}

EXPOSE 8000

CMD ["bash", "start.sh"]
