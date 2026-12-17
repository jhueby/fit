# Fit - personal WHOOP dashboard. Stdlib Python only, so the image is just the slim runtime + code.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FIT_PORT=8099 \
    FIT_DB=/data/fit.db

# unprivileged runtime user; /data holds the SQLite DB (tokens + health data), owner-only
RUN useradd --system --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin fit \
 && install -d -o fit -g fit -m 700 /data

WORKDIR /app
COPY app.py store.py whoop.py analytics.py ./
COPY static/ ./static/

USER fit
VOLUME ["/data"]
EXPOSE 8099
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8099/healthz', timeout=4).status == 200 else 1)"]
CMD ["python", "app.py"]
