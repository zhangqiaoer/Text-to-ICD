ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Only install runtime dependencies; application code is mounted at container runtime.
ARG PIP_INDEX_URL=""
COPY requirements.txt /tmp/requirements.txt
RUN if [ -n "${PIP_INDEX_URL}" ]; then \
        pip install --no-cache-dir -i "${PIP_INDEX_URL}" -r /tmp/requirements.txt; \
    else \
        pip install --no-cache-dir -r /tmp/requirements.txt; \
    fi && rm -f /tmp/requirements.txt

RUN mkdir -p /app/data /app/logs /app/models

EXPOSE 8005 7860

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8005", "--workers", "1", "--no-access-log"]
