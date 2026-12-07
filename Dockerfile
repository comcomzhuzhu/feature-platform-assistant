# 生产镜像：单进程运行 FastAPI（运行 worker 内嵌在同一进程里）。
# 迁移由 entrypoint 在启动前执行，见 docker/entrypoint.sh。
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 依赖单独一层，业务代码变更时可复用缓存；运行时统一 PostgreSQL。
# PIP_INDEX_URL 可在构建时覆盖为国内镜像。
ARG PIP_INDEX_URL=https://pypi.org/simple
COPY requirements.txt requirements.lock ./
RUN python -m pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" \
    -r requirements.txt -c requirements.lock

COPY alembic.ini ./
COPY migrations ./migrations
COPY feature_assistant ./feature_assistant
COPY ai_service ./ai_service
COPY docker/entrypoint.sh ./docker/entrypoint.sh

RUN useradd --create-home --uid 10001 appuser \
    && chmod +x ./docker/entrypoint.sh \
    && chown -R appuser:appuser /app

USER appuser
EXPOSE 8000 8100

ENTRYPOINT ["./docker/entrypoint.sh"]
