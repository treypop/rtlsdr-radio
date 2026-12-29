# RTL-SDR Radio Backend Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies for rtl_fm (FM) and ffmpeg (transcoding)
RUN apt-get update && apt-get install -y --no-install-recommends \
    rtl-sdr \
    librtlsdr0 \
    ffmpeg \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install welle-cli build dependencies and build from source
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    build-essential \
    cmake \
    librtlsdr-dev \
    libairspy-dev \
    libfftw3-dev \
    libfaad-dev \
    libmpg123-dev \
    libusb-1.0-0-dev \
    libmp3lame-dev \
    pkg-config \
    xxd \
    && git clone --depth 1 https://github.com/AlbrechtL/welle.io.git /tmp/welle.io \
    && cd /tmp/welle.io \
    && mkdir build && cd build \
    && cmake .. -DRTLSDR=ON -DBUILD_WELLE_IO=OFF -DBUILD_WELLE_CLI=ON \
    && make -j$(nproc) \
    && cp welle-cli /usr/local/bin/ \
    && cd / && rm -rf /tmp/welle.io \
    && apt-get purge -y git build-essential cmake pkg-config xxd \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Build nrsc5 (HD Radio / NRSC-5 decoder) from source.
# Build deps follow nrsc5's documented Debian instructions (libao is a hard
# dependency of the nrsc5 binary even though we capture its audio over a pipe, so
# libao4 is kept at runtime). The build may also fetch/build faad2, so this step
# needs network access and takes a few minutes.
# Override NRSC5_REF (branch or tag name) to pin a known-good version.
ARG NRSC5_REF=master
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    build-essential \
    cmake \
    autoconf \
    automake \
    libtool \
    pkg-config \
    libao-dev \
    libao4 \
    libfftw3-dev \
    librtlsdr-dev \
    && git clone --depth 1 --branch "${NRSC5_REF}" https://github.com/theori-io/nrsc5.git /tmp/nrsc5 \
    && cd /tmp/nrsc5 \
    && mkdir build && cd build \
    && ARCH="$(dpkg --print-architecture)" \
    && if [ "$ARCH" = "amd64" ]; then OPTS="-DUSE_SSE=ON"; \
       elif [ "$ARCH" = "arm64" ]; then OPTS="-DUSE_NEON=ON"; \
       else OPTS=""; fi \
    && cmake .. $OPTS \
    && make -j"$(nproc)" \
    && make install \
    && ldconfig \
    && cd / && rm -rf /tmp/nrsc5 \
    && apt-get purge -y git build-essential cmake autoconf automake libtool pkg-config libao-dev \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/* \
    && command -v nrsc5

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY app/ ./app/

ENV PYTHONUNBUFFERED=1

# Expose API port, FM stream port, and DAB+ welle-cli port
EXPOSE 9080 8188 8089

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:9080/api/tuner/status || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "9080"]
