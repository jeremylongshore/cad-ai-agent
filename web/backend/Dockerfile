# ─── Base image ───────────────────────────────────────────────────────
# Python 3.12 slim: small footprint, no dev headers.
FROM python:3.12-slim

WORKDIR /app

# ─── Environment variables ────────────────────────────────────────────
# MPLBACKEND=Agg: headless matplotlib (no display server needed).
# PYTHONDONTWRITEBYTECODE: skip .pyc files in container.
# PYTHONPATH: let imports find the pipeline source under src/.
ENV MPLBACKEND=Agg
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONPATH=/app/src
ENV DISPLAY=:99
ENV XDG_RUNTIME_DIR=/tmp/runtime-root

# ─── System dependencies + ODA File Converter (optional) ─────────────
# For optional DWG support, supply your licensed oda.deb at the repository root.
# Including the requirements file gives COPY a source on builds without ODA.
COPY web/backend/requirements.txt oda.deb* /tmp/
RUN apt-get update && apt-get install -y --no-install-recommends \
        libfontconfig1 libspatialindex-dev \
        xvfb libstdc++6 libxkbcommon0 libxkbcommon-x11-0 \
        libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
        libxcb-render-util0 libxcb-shape0 libxcb-xinerama0 \
        libxcb-cursor0 libxcb-xkb1 \
    && if [ -f /tmp/oda.deb ]; then \
         apt-get install -y --no-install-recommends \
             libopengl0 libegl1 libglib2.0-0 libdbus-1-3 /tmp/oda.deb \
         && command -v ODAFileConverter; \
       fi \
    && rm -f /tmp/oda.deb \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Run the application without root privileges.
RUN groupadd --system app && useradd --system --gid app --create-home --home-dir /home/app app

# ─── Python dependencies ─────────────────────────────────────────────
# Single pip install layer for cacheability.
COPY pyproject.toml README.md CHANGELOG.md LICENSE ./
COPY web/backend/requirements.txt web/backend/requirements-pillow.txt ./
COPY src/ ./src/
# Build the pinned upstream Pillow fix, keeping only runtime libraries.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libjpeg-dev zlib1g-dev libfreetype6-dev \
        libjpeg62-turbo zlib1g libfreetype6 \
    && pip install --no-cache-dir -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential libjpeg-dev zlib1g-dev libfreetype6-dev \
    && rm -rf /var/lib/apt/lists/*

COPY web/backend/ ./web/backend/
COPY scripts/verify_oda_install.py scripts/verify_pillow.py ./scripts/

# ─── Runtime ──────────────────────────────────────────────────────────
# Create XDG_RUNTIME_DIR so Qt6 doesn't emit stderr warnings
# (ezdxf treats ANY stderr from ODA as failure on Linux).
RUN mkdir -p /tmp/runtime-root \
    && chown -R app:app /app /tmp/runtime-root \
    && chmod 700 /tmp/runtime-root

USER app
RUN python scripts/verify_pillow.py
RUN if command -v ODAFileConverter >/dev/null; then python scripts/verify_oda_install.py; fi

ENV PORT=8080
EXPOSE 8080

# Uvicorn with info-level logging.  Serve the API on the container port.
CMD ["uvicorn", "web.backend.main:app", "--host", "0.0.0.0", "--port", "8080", "--log-level", "info"]
