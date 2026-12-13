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
RUN pip install --no-cache-dir -r "${API_REQUIREMENTS}"

COPY web/backend/ ./web/backend/

RUN groupadd --system app && useradd --system --gid app --create-home --home-dir /home/app app
USER app

ENV PORT=8080
EXPOSE 8080

CMD ["uvicorn", "web.backend.main:app", "--host", "0.0.0.0", "--port", "8080"]
