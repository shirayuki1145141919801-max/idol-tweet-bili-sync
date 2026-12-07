FROM node:22-bookworm-slim

ENV PATH="/opt/venv/bin:$PATH" \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    X_PLAYWRIGHT_HEADLESS=true \
    BILI_HEADLESS=true \
    ADMIN_AUTH_ENABLED=true

WORKDIR /app

COPY requirements.txt ./
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg fonts-noto-cjk libatomic1 python3-venv \
    && python3 -m venv /opt/venv \
    && pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o node -g node data storage screenshots

COPY app/ ./app/

USER node
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
