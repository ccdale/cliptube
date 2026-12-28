# Copyright (C) 2026 ccdale
# Modified by ccdale on 2026-12-28.
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License, version 3 or later.
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
FROM ghcr.io/astral-sh/uv:latest AS uv
FROM denoland/deno:bin AS deno
FROM python:3.11-slim

COPY --from=uv /uv /usr/local/bin/uv
COPY --from=deno /deno /usr/local/bin/deno
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg gosu \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN uv pip install --system --no-cache . 'yt-dlp[default]'
COPY scripts/backend-entrypoint.sh /usr/local/bin/backend-entrypoint
WORKDIR /downloads
ENV HOME=/config DENO_DIR=/config/deno
ENTRYPOINT ["sh", "/usr/local/bin/backend-entrypoint"]
CMD ["cliptube-backend", "--config", "/config/backend.cfg"]
