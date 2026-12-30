# Imagem única para coletor e api (mudam só o comando).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    WIMM_DATA_DIR=/data \
    TZ=America/Fortaleza

COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml README.md ./
RUN uv sync --no-dev --no-install-project
COPY src ./src
RUN uv sync --no-dev

# ------------------------------------------------------------------ coletor
FROM base AS coletor
ARG SUPERCRONIC_VERSION=v0.2.52
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && ARCH="${TARGETARCH:-amd64}" \
    && case "$ARCH" in \
         amd64) SHA=e618162b8c48b42027460defcfebf68349011c99c65e263a9965623a035be48f ;; \
         arm64) SHA=24b5a952bd025cb4d49f900b9c68e3d7c525e155296b08457cb9bc6514be2a1d ;; \
         *) echo "arquitetura sem supercronic: $ARCH"; exit 1 ;; \
       esac \
    && curl -fsSL -o /usr/local/bin/supercronic \
         "https://github.com/aptible/supercronic/releases/download/${SUPERCRONIC_VERSION}/supercronic-linux-${ARCH}" \
    && echo "${SHA}  /usr/local/bin/supercronic" | sha256sum -c - \
    && chmod +x /usr/local/bin/supercronic
COPY docker/crontab /etc/wimm/crontab
CMD ["supercronic", "-passthrough-logs", "/etc/wimm/crontab"]

# ------------------------------------------------------------------ api
FROM base AS api
EXPOSE 8000
CMD ["uvicorn", "wimm.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
