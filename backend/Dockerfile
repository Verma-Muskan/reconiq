FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STORAGE_DIR=/data/storage     OCR_CACHE_DIR=/data/models

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt

# Optional OCR for scanned documents (large). Build with: docker compose build --build-arg INSTALL_OCR=true api
ARG INSTALL_OCR=false
COPY requirements-ocr.txt .
RUN if [ "$INSTALL_OCR" = "true" ]; then       apt-get update       && apt-get install -y --no-install-recommends libgomp1 libglib2.0-0 libgl1       && rm -rf /var/lib/apt/lists/*       && pip install --no-cache-dir --disable-pip-version-check -r requirements-ocr.txt;     fi

RUN useradd --create-home --uid 10001 reconiq \
    && mkdir -p /data/storage /data/models \
    && chown -R reconiq /data

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app

USER reconiq
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"

CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
