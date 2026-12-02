FROM python:3.14-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini /app/alembic.ini
COPY backend/ /app/backend/
COPY data-pipelines/sample_data/ /app/data-pipelines/sample_data/
RUN chmod +x /app/backend/docker-entrypoint.sh

EXPOSE 8000

ENV PYTHONPATH=/app
ENV ENVIRONMENT=production

CMD ["/app/backend/docker-entrypoint.sh"]
