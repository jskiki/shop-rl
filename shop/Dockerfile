# 四个服务共用一个镜像，由 compose.yml 决定启动哪一个
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

FROM python:3.12.16-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /srv
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_DOWNLOADS=never PATH=/opt/venv/bin:$PATH
# 先装依赖再复制代码：只改代码时不用重装依赖
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-cache --only-group shop
COPY shop ./shop
USER nobody
