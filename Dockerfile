# 1) 前端构建：只把 dist 带进运行镜像，不在运行时带 Node/源码
FROM node:22-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# 2) 运行时：Python 3.12 + 应用代码 + 已构建的 dist
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
RUN pip install --no-cache-dir ".[oidc]"

COPY alembic ./alembic
COPY alembic.ini ./
COPY --from=web /src/web/dist ./web/dist

# 非 root 运行；只把需要持久化的 /app/var 交给运行用户
RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /app/var \
 && chown -R appuser:appuser /app/var

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
