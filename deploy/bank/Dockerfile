# Image của một ngân hàng thành viên (demo/src_bank); không chứa mã NAPAS, chỉ gọi NAPAS qua HTTP.
# 1. Build giao diện React (demo/src_bank/ui) thành tệp tĩnh; image chạy không cần Node.
FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY demo/src_bank/ui/package.json demo/src_bank/ui/package-lock.json ./
RUN npm ci
COPY demo/src_bank/ui ./
RUN npm run build -- --outDir /web

# 2. Image chạy ngân hàng: FastAPI phục vụ bản build tại "/" và "/static".
FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8
COPY pyproject.toml uv.lock ./
COPY services/gateway/pyproject.toml ./services/gateway/
COPY services/participants/pyproject.toml ./services/participants/
COPY services/switching/pyproject.toml ./services/switching/
COPY services/settlement/pyproject.toml ./services/settlement/
COPY demo/src_bank ./demo/src_bank
COPY --from=ui /web ./demo/src_bank/web
RUN uv sync --locked --package napas-bank-demo --no-dev --no-install-project
RUN useradd --create-home bank && mkdir /keys && chown bank /keys
USER bank
ENV PATH=/app/.venv/bin:$PATH
WORKDIR /app/demo/src_bank
