# Personal AI OS - Oracle Cloud ARM64 Deployment
FROM python:3.12-slim-bookworm

ARG TARGETARCH

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libsqlite3-dev \
    curl \
    ca-certificates \
    unzip \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install Deno (required by yt-dlp for YouTube JS challenge solving).
# Placed before COPY requirements.txt so dependency-layer caching is not
# invalidated by Deno downloads. Runs as root, before USER appuser.
RUN set -eux; \
    case "$TARGETARCH" in \
      amd64) deno_arch="x86_64" ;; \
      arm64) deno_arch="aarch64" ;; \
      *) deno_arch="x86_64" ;; \
    esac; \
    curl -fsSL -o /tmp/deno.zip "https://github.com/denoland/deno/releases/latest/download/deno-${deno_arch}-unknown-linux-gnu.zip"; \
    unzip -q /tmp/deno.zip -d /usr/local/bin; \
    rm /tmp/deno.zip; \
    chmod +x /usr/local/bin/deno; \
    deno --version

# Create non-root user (UID 1001 matches ubuntu user on Oracle Cloud host)
RUN useradd -m -u 1001 appuser

# Set work directory
WORKDIR /app

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY app/ ./app/
COPY pyproject.toml .

# Create data directories
RUN mkdir -p /app/data/tmp /app/data/backups /app/data/captures && \
    chown -R appuser:appuser /app

# Switch to non-root
USER appuser

# Environment
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/api/meta || exit 1

# Run
EXPOSE 8000
CMD ["python", "-m", "app.main"]
