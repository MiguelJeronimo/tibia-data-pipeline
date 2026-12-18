FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    WORK_DIR=/tmp/tibia-pipeline

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install . && useradd --create-home --uid 10001 pipeline

USER pipeline
ENTRYPOINT ["python", "-m", "tibia_pipeline"]
# Por defecto ejecuta el job una vez y termina (sirve para cron del host o `docker compose run`).
CMD ["run"]
