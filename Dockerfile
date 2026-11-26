# Hosted JobPilot: one Railway service running `jobpilot-hosted run` (web + worker).
# The volume is mounted at /data (users/<id>/ homes + control.db). Nothing secret is baked
# in: every key comes from Railway variables at run time (see railway.toml).
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    JOBPILOT_HOSTED=1 \
    JOBPILOT_DATA=/data \
    HF_HOME=/app/hf \
    PATH="/app/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /usr/local/bin/uv
WORKDIR /app

# Dependencies first (cached layer): the locked set, hosted group only. Voice (faster-whisper
# plus its `small` model, fetched here at build time so the app never downloads) is on by
# default; --build-arg WITH_VOICE=0 builds without it and voice notes get "please type".
ARG WITH_VOICE=1
COPY pyproject.toml uv.lock README.md ./
# The model is pinned to one Hugging Face commit and fetched in this cached layer, so a
# code-only deploy doesn't re-download it. refs/main points at the pin so the app's
# local-only lookup finds it; HF_HUB_OFFLINE=1 (below) means it can never fetch at run time.
ARG WHISPER_REPO=Systran/faster-whisper-small
ARG WHISPER_REV=536b0662742c02347bc0e980a01041f333bce120
RUN uv sync --frozen --no-dev --no-default-groups --group hosted \
    $( [ "$WITH_VOICE" = "1" ] && echo "--group voice" ) --no-install-project \
    && if [ "$WITH_VOICE" = "1" ]; then \
         /app/.venv/bin/python -c "from huggingface_hub import snapshot_download as d; d('$WHISPER_REPO', revision='$WHISPER_REV')" \
         && d="$HF_HOME/hub/models--$(echo $WHISPER_REPO | sed 's#/#--#')" \
         && mkdir -p "$d/refs" && printf '%s' "$WHISPER_REV" > "$d/refs/main" \
         && chmod -R a+rX "$HF_HOME"; fi
ENV HF_HUB_OFFLINE=1

COPY src ./src
RUN uv sync --frozen --no-dev --no-default-groups --group hosted \
    $( [ "$WITH_VOICE" = "1" ] && echo "--group voice" ) \
    && mkdir -p /data \
    && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin jobpilot

# Railway mounts the volume root-owned at run time, so the container STARTS as root only to
# chown /data, then the entrypoint drops to uid 10001 (setpriv, util-linux) before exec'ing
# the app. Escape hatch if the volume ever refuses chown: JOBPILOT_RUN_AS_ROOT=1.
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 755 /usr/local/bin/docker-entrypoint.sh
EXPOSE 8000
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["jobpilot-hosted", "run"]
