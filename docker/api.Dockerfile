# TraceLab API + worker image (Python service).
#
# One image, two commands: `tracelab-api` and `tracelab-worker`. They share the
# same code, migrations and settings, so shipping them separately would only
# risk them drifting apart.
#
# Build from the repository root:
#   docker build -f docker/api.Dockerfile -t tracelab/api:local .

FROM python:3.13-slim AS build
WORKDIR /repo

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

# Build tools are needed only while the wheels are built. Versions come from the
# base image's Debian snapshot on purpose: pinning build-essential would rot
# against the python:3.13-slim tag, which is pinned by digest when it matters.
# hadolint ignore=DL3008
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

COPY backend/pyproject.toml ./backend/
COPY shared/pyproject.toml ./shared/
COPY sdk/python/pyproject.toml ./sdk/python/

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY shared ./shared
COPY backend ./backend
COPY sdk/python ./sdk/python
RUN pip install ./shared ./backend ./sdk/python

FROM python:3.13-slim AS runtime
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TRACELAB_HOST=0.0.0.0 \
    TRACELAB_PORT=8787

RUN useradd --system --uid 10001 --create-home tracelab

# The wheel carries alembic.ini and the revisions, so no source tree is copied
# here: `tracelab-db upgrade` resolves them from the installed package.
COPY --from=build /opt/venv /opt/venv

WORKDIR /app
USER tracelab
EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=3s --start-period=15s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=2).status == 200 else 1)"

# Migrations run here rather than in the worker, so `docker compose up` on a
# fresh volume is one command; the worker waits for the API to be healthy.
CMD ["sh", "-c", "tracelab-db upgrade && tracelab-db ensure --project \"${TRACELAB_PROJECT_ID:-default}\" && exec tracelab-api"]
