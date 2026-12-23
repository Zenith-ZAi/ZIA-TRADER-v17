# B18: multi-architecture manifest digests; rebuild and scan deliberately.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
COPY --from=ghcr.io/astral-sh/uv:0.12.19@sha256:04d046b13e60d6bcec73cbc5e1cad25d680dea90c8573340950a0ac2d1aef424 /uv /uvx /bin/

LABEL org.opencontainers.image.title="zia-trader" \
      org.opencontainers.image.description="ZIA trading research API and disabled-by-default worker" \
      org.opencontainers.image.licenses="UNLICENSED"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONOPTIMIZE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONNOUSERSITE=1

WORKDIR /app

RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.lock ./
RUN uv pip sync --system --torch-backend cpu --no-cache requirements.lock \
    && uv pip check --system \
    && python -m pip uninstall -y pip \
    && rm -f /bin/uv /bin/uvx

COPY . .
RUN mkdir -p /app/data /app/models /app/logs \
    && groupadd --system nonroot \
    && useradd --system --gid nonroot --create-home nonroot \
    && chown -R nonroot:nonroot /app

USER nonroot:nonroot

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/livez', timeout=3)"]

CMD ["python", "main.py"]
