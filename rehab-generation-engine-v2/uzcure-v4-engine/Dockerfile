FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 V4_HOST=0.0.0.0 V4_PORT=8080 V4_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 v4 && mkdir /data && chown v4 /data
COPY uzcure_v4 ./uzcure_v4
COPY sql ./sql
# The commit this image is built from (docker build --build-arg GIT_COMMIT_SHA=$(git rev-parse HEAD)); "unknown" is
# read as absent (config._identity). The image id is passed at start: -e V4_IMAGE_ID=$(docker image inspect ...).
ARG GIT_COMMIT_SHA=unknown
ENV V4_GIT_COMMIT=$GIT_COMMIT_SHA
USER v4
VOLUME ["/data"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health',timeout=4).status==200 else 1)"
CMD ["python", "-m", "uzcure_v4.api"]
