# Multi-runtime Containerfile for Julius (Python 3.12 + Node.js 22 LTS)
FROM docker.io/library/node:22-bookworm-slim AS node_runtime

FROM docker.io/library/python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

WORKDIR /workspace

COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node_runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        git \
        libportaudio2 \
        libxkbcommon-x11-0 \
        xclip \
        xvfb \
    && rm -rf /var/lib/apt/lists/*

COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src/tui_ts/package.json src/tui_ts/package-lock.json ./src/tui_ts/
RUN cd src/tui_ts && npm ci && npm cache clean --force

COPY . .
RUN cd src/tui_ts && npm run build

CMD ["bash"]
