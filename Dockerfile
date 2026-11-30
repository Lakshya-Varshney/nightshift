# One image for the agent and the control plane. They differ only in command, environment and
# credentials (see docker-compose.yml), so a code change cannot give one of them the other's keys.
# Pinned to the multi-arch index digest of python:3.12-slim (amd64 and arm64 both resolve from it), so a base-image update
# cannot change what a judge builds. To move forward on purpose: `docker buildx imagetools inspect python:3.12-slim`.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE constraints.txt ./
COPY src ./src
RUN pip install -c constraints.txt .

RUN useradd --uid 10001 --create-home nightshift \
    && mkdir -p /data/landing /data/notices /data/outbox /data/traces \
    && chown -R nightshift /data

# The container starts as root only long enough for docker/entrypoint.py to open the bind-mounted data folders (a Linux host
# needs that; Docker Desktop hides it), then the application runs as uid 10001. See the file for why.
COPY docker/entrypoint.py /usr/local/bin/ns-entrypoint.py
ENTRYPOINT ["python", "/usr/local/bin/ns-entrypoint.py"]
CMD ["python", "-m", "nightshift", "up-check"]
