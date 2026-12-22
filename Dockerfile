FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8010 WEB_CONCURRENCY=1
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r backend/requirements.txt \
    && groupadd --gid 10001 genie \
    && useradd --uid 10001 --gid 10001 --no-create-home genie
COPY alembic.ini .
COPY backend/__init__.py backend/__init__.py
COPY backend/app backend/app
COPY backend/alembic backend/alembic
COPY scripts/__init__.py scripts/migrate.py scripts/
USER 10001:10001
EXPOSE 8010
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD ["python","-c","import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/ready', timeout=4).close()"]
CMD ["sh","-c","exec uvicorn backend.app.main:app --host 0.0.0.0 --port \"$PORT\" --workers \"$WEB_CONCURRENCY\" --no-access-log --timeout-graceful-shutdown 55"]
