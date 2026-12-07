# Tailwind: public read-only web app + embedded scanner. Python standard library only, no pip install needed.
# Works on Railway, Fly.io, Render (docker runtime) or anywhere that runs a container.
FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    TAILWIND_PUBLIC=1 TAILWIND_EMBEDDED_WATCHER=1 TAILWIND_DB=/data/tailwind.db
WORKDIR /app
RUN useradd --create-home --uid 10001 tailwind && mkdir -p /data && chown tailwind /data
COPY --chown=tailwind scan.py dashboard.py ./
COPY --chown=tailwind scanner ./scanner
COPY --chown=tailwind dashboard ./dashboard
COPY --chown=tailwind seed ./seed
COPY --chown=tailwind config ./config
COPY --chown=tailwind docs/hints-template.json ./docs/hints-template.json
USER tailwind
# The platform sets $PORT (Railway, Render, Fly via fly.toml); the app binds 0.0.0.0:$PORT. Mount a volume on /data to keep history across deploys.
EXPOSE 8787
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/healthz'%os.environ.get('PORT','8787'),timeout=4)" || exit 1
CMD ["python", "dashboard.py"]
