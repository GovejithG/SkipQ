FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SKIPQ_SERVE_FRONTEND=1
WORKDIR /app/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./
COPY --from=frontend /build/dist /app/frontend/dist
EXPOSE 10000
CMD ["sh", "-ec", "export ALLOWED_ORIGINS=\"${ALLOWED_ORIGINS:-${RENDER_EXTERNAL_URL:?Set ALLOWED_ORIGINS to your frontend origin}}\"; python -m alembic upgrade head; if [ \"${SKIPQ_SEED_DEMO:-0}\" = 1 ]; then python -m app.seed --if-empty; fi; exec python -m uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-10000}\" --workers 1 --no-access-log"]
