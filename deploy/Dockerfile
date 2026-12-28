FROM node:26.3.1-bookworm-slim@sha256:9898bb74f4ee319780e87819df703b3633113bc3422f151fd11155cf974a2749 AS browser
WORKDIR /build
COPY web/package*.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY web/index.html web/tsconfig.json web/notices.mjs ./
COPY examples/stock.csv /examples/stock.csv
COPY web/src/ ./src/
COPY web/public/ ./public/
RUN npm run build

FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2 AS web
RUN --mount=type=tmpfs,target=/root/.cache mkdir /site && chown 10001:10001 /site
COPY --from=browser /build/dist /release
ARG SPACEFIT_BUILD=source
LABEL io.spacefit.inputs=$SPACEFIT_BUILD
USER 10001:10001
CMD ["cp", "-R", "/release/.", "/site/"]

FROM rclone/rclone:1.76.1@sha256:62dae32d3bf7a5d665b6bdb184ae8a154f94a4ef3481de0172d9f25768166134 AS object-storage

FROM alpine:3.23@sha256:469c9ea410b9215eaee7976ba6c0639039b444be8e5d638f7abbada189971eb2 AS storage
RUN --mount=type=tmpfs,target=/root/.cache mkdir -p /data/spacefit-dev && chown -R 10001:10001 /data
COPY --from=object-storage /usr/local/bin/rclone /usr/local/bin/rclone
USER 10001:10001
ENTRYPOINT ["/bin/sh", "-ec", "export RCLONE_AUTH_KEY=$(cat /run/secrets/access) && exec rclone serve s3 /data --addr :9000 --config /dev/null --log-level ERROR"]

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12.16-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS base
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
COPY pyproject.toml uv.lock ./

FROM base AS packages
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_NO_CACHE=1

FROM packages AS backend-packages
RUN uv sync --frozen --no-dev --extra api --no-install-project --no-build

FROM packages AS ml-packages
RUN uv sync --frozen --no-dev --extra inference --no-install-project --no-build

FROM packages AS training-packages
RUN uv sync --frozen --no-dev --extra train --no-install-project --no-build

FROM base AS fonts
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core=2.37-6

FROM base AS api
COPY --from=fonts /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
COPY --from=fonts /usr/share/doc/fonts-dejavu-core/copyright /usr/share/doc/fonts-dejavu-core/copyright
COPY --from=backend-packages /app/.venv /app/.venv
COPY spacefit/ ./spacefit/
COPY migrations/ ./migrations/
ARG SPACEFIT_BUILD=source
LABEL io.spacefit.inputs=$SPACEFIT_BUILD
USER 10001:10001
ENTRYPOINT ["python","-m","spacefit.cli"]
CMD ["api","--host","0.0.0.0","--port","8080"]

FROM base AS vision
COPY spacefit/__init__.py spacefit/runtime.py ./spacefit/
COPY spacefit/domain/ ./spacefit/domain/
COPY spacefit/adapters/__init__.py spacefit/adapters/inspector.py spacefit/adapters/inspect_file.py ./spacefit/adapters/
COPY spacefit/service/__init__.py spacefit/service/errors.py ./spacefit/service/
COPY recognition/ ./recognition/
USER 10001:10001

FROM vision AS ml
ARG SPACEFIT_BUILD=source
LABEL io.spacefit.inputs=$SPACEFIT_BUILD
COPY --from=ml-packages /app/.venv /app/.venv
ENTRYPOINT ["python","-m","recognition.http"]

FROM vision AS train
COPY --from=training-packages /app/.venv /app/.venv
COPY spacefit/service/scale.py ./spacefit/service/
COPY training/ ./training/
ARG SPACEFIT_BUILD=source
LABEL io.spacefit.inputs=$SPACEFIT_BUILD
ENTRYPOINT ["python","-m","training.train"]
