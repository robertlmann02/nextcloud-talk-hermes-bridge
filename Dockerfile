FROM python:3.11-slim

LABEL org.opencontainers.image.title="Nextcloud Talk Hermes Bridge" \
      org.opencontainers.image.description="Self-hosted AI integration for Nextcloud Talk and Hermes Agent, maintained by MannIndustries" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="1.1.0"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HERMES_YOLO=0 HERMES_ACCEPT_HOOKS=0 HERMES_TOOLSETS=web,vision TALK_LOG_CONVERSATIONS=0 \
    TALK_BRIDGE_BIND=0.0.0.0 TALK_BRIDGE_PORT=8788 HERMES_PROFILE=default \
    HERMES_HOME_DIR=/app/hermes-home \
    TALK_BRIDGE_STATE_DIR=/nc_app_hermes_talk_bridge_data \
    TALK_CONTEXT_DIR=/nc_app_hermes_talk_bridge_data/context \
    TALK_BRIDGE_LOG=/nc_app_hermes_talk_bridge_data/bridge.log

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg poppler-utils openssh-client sshpass \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY nextcloud_talk_hermes_bridge ./nextcloud_talk_hermes_bridge
COPY hermes_plugins ./hermes_plugins
RUN python -m pip install --no-cache-dir .

# Deliberately no floating/HEAD Hermes install. Supply an independently tested,
# immutable compatible requirement, or a separately provisioned runtime mount.
# The default image is bridge-only, NOT a ready-to-run model backend.
ARG HERMES_REQUIREMENT=""
RUN if [ -n "$HERMES_REQUIREMENT" ]; then python -m pip install --no-cache-dir "$HERMES_REQUIREMENT"; fi
RUN groupadd --gid 10001 bridge && useradd --uid 10001 --gid bridge --create-home bridge \
    && mkdir -p /app/hermes-home /nc_app_hermes_talk_bridge_data \
    && chown -R bridge:bridge /app/hermes-home /nc_app_hermes_talk_bridge_data
USER bridge
EXPOSE 8788
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; port=os.environ.get('APP_PORT') or os.environ.get('TALK_BRIDGE_PORT','8788'); urllib.request.urlopen(f'http://127.0.0.1:{port}/heartbeat', timeout=3).read()"
ENTRYPOINT ["python", "-m", "nextcloud_talk_hermes_bridge.bridge"]
