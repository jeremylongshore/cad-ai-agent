FROM python:3.12-slim

WORKDIR /app

ENV MPLBACKEND=Agg
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONPATH=/app/src

# Read selected sheet labels locally, including lettering on scanned sheets.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# Install Python deps (everything in one layer)
COPY pyproject.toml README.md CHANGELOG.md LICENSE ./
COPY web/backend/requirements*.txt ./
COPY src/ ./src/
ARG API_REQUIREMENTS=requirements.txt
# Build the pinned upstream Pillow fix, keeping only runtime libraries.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libjpeg-dev zlib1g-dev libfreetype6-dev \
        libjpeg62-turbo zlib1g libfreetype6 \
    && pip install --no-cache-dir -r "${API_REQUIREMENTS}" \
    && apt-get purge -y --auto-remove build-essential libjpeg-dev zlib1g-dev libfreetype6-dev \
    && rm -rf /var/lib/apt/lists/*

# Even the no-VTK Open CASCADE wheel links against libGL.
RUN if [ "$API_REQUIREMENTS" = requirements-bim.txt ]; then \
        apt-get update && apt-get install -y --no-install-recommends libgl1 \
        && rm -rf /var/lib/apt/lists/*; \
    fi

COPY web/backend/ ./web/backend/
COPY scripts/verify_pillow.py ./scripts/verify_pillow.py

# A private checkout can have 0600 files and 0700 directories. Keep the code
# root-owned while allowing the runtime group to read it.
RUN groupadd --system app && useradd --system --gid app --create-home --home-dir /home/app app \
    && chgrp -R app src web scripts \
    && chmod -R g+rX,go-w src web scripts
USER app
RUN python scripts/verify_pillow.py
RUN if [ "$API_REQUIREMENTS" = requirements-bim.txt ]; then \
        python -c "from cad_dxf_agent.bim import solid_worker"; \
    fi

ENV PORT=8080
EXPOSE 8080

CMD ["uvicorn", "web.backend.main:app", "--host", "0.0.0.0", "--port", "8080"]
