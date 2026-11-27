# One image for the agent and the control plane. They differ only in command, environment and
# credentials (see docker-compose.yml), so a code change cannot give one of them the other's keys.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install .

RUN useradd --uid 10001 --create-home nightshift \
    && mkdir -p /data/landing /data/notices /data/outbox /data/traces \
    && chown -R nightshift /data
USER nightshift

CMD ["python", "-m", "nightshift", "up-check"]
