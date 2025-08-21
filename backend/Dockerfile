FROM python:3.11-slim

# Install sqlite3 CLI for in-container debugging
RUN apt-get update \
 && apt-get install -y --no-install-recommends sqlite3 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend /app
# Copy initial data (docker-compose will also mount ./data over /data)
COPY data /app/../data

ENV DB_PATH=/app/../data/app.db

EXPOSE 8000
# Build DB from BOTH files, then serve
CMD ["bash", "-lc", "python db_init.py && gunicorn -w 2 -b 0.0.0.0:8000 app:app"]
