# Multi-runtime image: Node.js 22 LTS + Python 3.12
FROM node:22-bookworm-slim AS node_runtime

FROM python:3.12-slim-bookworm

# Set environment variables
ENV PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers

WORKDIR /app

# Install Node.js 22 LTS runtime (for TypeScript TUI and julius link)
COPY --from=node_runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node_runtime /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -sf ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

# Install system dependencies required for PyQt6, Playwright, and audio
RUN apt-get update && apt-get install -y --no-install-recommends \
    # PyQt6 dependencies
    libegl1 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 \
    libxcb-keysyms1 libxcb-shape0 libdbus-1-3 libx11-xcb1 \
    libfontconfig1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    # X11 dependencies for GUI
    libxcomposite1 libxcursor1 libxdamage1 libxrandr2 libxtst6 \
    # Sounddevice / Audio dependencies
    libportaudio2 libasound2-dev \
    # Playwright dependencies
    curl gnupg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy all requirements manifests so -r requirements-*.txt includes resolve
COPY requirements*.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Install Playwright browser dependencies and chromium into shared non-root path
RUN playwright install-deps chromium && playwright install chromium

# Install TypeScript TUI dependencies before copying full source
COPY src/tui_ts/package.json src/tui_ts/package-lock.json ./src/tui_ts/
RUN cd src/tui_ts && npm ci && npm cache clean --force

# Copy the application code and build TypeScript TUI
COPY . .
RUN cd src/tui_ts && npm run build

# Create and switch to non-root user
RUN groupadd -r julius && useradd -r -g julius -m -d /home/julius julius \
    && chown -R julius:julius /app /home/julius /opt/pw-browsers
USER julius

# Run the GUI application
CMD ["python3", "julius_gui.py"]
