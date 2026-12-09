# DashPrise container image.
#
#   docker build -t dashprise .          -> production image (default target)
#   docker compose up                    -> development, see compose.yaml
#
# Stages:
#   base        dependencies + application code, shared by everything below
#   dev         base + test/dev dependencies and the tests (used by compose.yaml)
#   production  base, run by a plain uvicorn with no reload (the default)

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so a code change doesn't reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt

# Unprivileged user; /data holds the SQLite database and is meant to be a
# volume, so the data survives rebuilding or recreating the container.
RUN useradd --create-home --uid 1000 dashprise \
    && mkdir /data \
    && chown dashprise:dashprise /data
ENV DATABASE_URL=sqlite:////data/dashprise.db
VOLUME /data

COPY app ./app
COPY scripts ./scripts

EXPOSE 8000


FROM base AS dev

COPY requirements-dev.txt .
RUN pip install -r requirements-dev.txt
COPY pytest.ini .
COPY tests ./tests

USER dashprise
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-include", "*.json"]


FROM base AS production

# Production refuses to start without a private SECRET_KEY (see
# app/config.py): pass one with `-e SECRET_KEY=...` or an env file.
ENV DASHPRISE_ENV=production

USER dashprise
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
