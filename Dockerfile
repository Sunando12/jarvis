FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    JARVIS_CLOUD_DB=/data/cloud_jarvis.sqlite3

WORKDIR /app

RUN pip install --no-cache-dir fastapi uvicorn[standard] websockets pydantic numpy

COPY core/ /app/core/
COPY cloud/ /app/cloud/
COPY tools/ /app/tools/
COPY config.py /app/config.py
COPY memory_store.py /app/memory_store.py
COPY logging_setup.py /app/logging_setup.py

RUN useradd --create-home --shell /bin/bash jarvis && \
    mkdir -p /data /app/logs && \
    chown -R jarvis:jarvis /data /app/logs

USER jarvis
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "cloud.app:app", "--host", "0.0.0.0", "--port", "8000"]
