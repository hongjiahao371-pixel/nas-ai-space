FROM debian:bookworm-slim AS gpr-build
RUN apt-get update && apt-get install -y --no-install-recommends cmake g++ make && rm -rf /var/lib/apt/lists/*
COPY third_party/gopro-gpr /gpr
RUN sh /gpr/build.sh /usr/local/bin/gpr_tools

FROM rust:1.92-slim-bookworm@sha256:f1f73538ebe623fd3673a35aff3df358ae1084c64c55646516e5b17b321b6c9b AS indd-build
COPY third_party/indd-utils /indd-vendor
RUN echo "1bcf722a3a28dd7d1a7b0bd592d76a7ba4131f01757503b60ce07c26aaf90093  /indd-vendor/source.tar.gz" | sha256sum -c - \
    && mkdir /indd-src && tar -xzf /indd-vendor/source.tar.gz -C /indd-src --strip-components=1 \
    && cp /indd-vendor/story.rs /indd-src/src/model/story.rs
WORKDIR /indd-src
RUN cargo build --release --locked --offline

FROM python:3.12-slim-bookworm AS sqlite-build
RUN apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
COPY scripts/build-sqlite.py /tmp/build-sqlite.py
RUN python /tmp/build-sqlite.py /sqlite
COPY scripts/pillow-backport.py /tmp/pillow-backport.py
COPY third_party/pillow-imagemath/src/ /tmp/imagemath-src/
RUN python /tmp/pillow-backport.py build --source /tmp/imagemath-src --output /imagemath

FROM python:3.12-slim-bookworm
COPY --from=gpr-build /usr/local/bin/gpr_tools /usr/local/bin/gpr_tools
COPY third_party/gopro-gpr /usr/local/share/nas-ai-space/gopro-gpr
COPY --from=indd-build /indd-src/target/release/indd /usr/local/bin/nas-ai-indd
COPY third_party/indd-utils /usr/local/share/nas-ai-space/indd-utils
COPY --from=sqlite-build /sqlite/libsqlite3.so.0 /usr/local/lib/libsqlite3.so.0
# ARM multiarch system directories can precede /usr/local/lib in ldconfig.
# Explicitly resolve the pinned WAL-fix library on both supported architectures.
ENV LD_LIBRARY_PATH=/usr/local/lib
RUN ldconfig && python -c "import sqlite3; assert sqlite3.sqlite_version_info >= (3, 51, 3)"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ghostscript libreoffice-writer libreoffice-calc libreoffice-impress libreoffice-draw libcdr-tools scribus ffmpeg poppler-utils libgl1 libglib2.0-0 pciutils fonts-wqy-zenhei tzdata \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt requirements.lock.txt ./
RUN pip install --no-cache-dir -r requirements.lock.txt

COPY --from=sqlite-build /imagemath /tmp/imagemath
COPY scripts/pillow-backport.py /tmp/pillow-backport.py
COPY third_party/pillow-imagemath/ /usr/local/share/nas-ai-space/pillow-imagemath/
RUN python /tmp/pillow-backport.py install --output /tmp/imagemath && rm -rf /tmp/imagemath /tmp/pillow-backport.py

# The same amd64 release also serves NAS installations using Intel Quick Sync.
RUN if [ "$(dpkg --print-architecture)" = amd64 ]; then \
        apt-get update && apt-get install -y --no-install-recommends intel-media-va-driver libmfx-gen1.2 \
        && rm -rf /var/lib/apt/lists/*; fi

COPY scripts/pin-search-pages.py /usr/local/bin/nas-ai-pin-search-pages.py
COPY scripts/pin-runtime-code.py /usr/local/bin/nas-ai-pin-runtime-code.py
COPY app ./app
COPY integrations/browser-clipper ./integrations/browser-clipper
COPY models ./models
COPY scripts/restore-recovery.py ./scripts/restore-recovery.py

# Retain the Intel deployment's code paths and its independent data mount.
RUN mkdir -p /opt/nas-ai-space && ln -s /app/app /app/scripts /app/models /app/integrations /app/requirements.txt /app/requirements.lock.txt /opt/nas-ai-space/
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--no-server-header"]
