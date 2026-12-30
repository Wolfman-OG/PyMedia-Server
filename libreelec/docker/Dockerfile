# PyMedia server for LibreELEC (runs on LibreELEC's Docker add-on).
# Build from the repository root:   docker build -f libreelec/docker/Dockerfile -t pymedia .
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYMEDIA_DATA=/data \
    PYMEDIA_PORT=8420

# ffmpeg: thumbnails, subtitle extraction, transcoding.
# The VA-API drivers let ffmpeg use the Intel / AMD graphics chip for transcoding (optional, off by default).
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates tzdata \
      intel-media-va-driver i965-va-driver mesa-va-drivers vainfo \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/pymedia
COPY libreelec/docker/requirements-server.txt /tmp/requirements-server.txt
RUN pip install -r /tmp/requirements-server.txt && rm /tmp/requirements-server.txt

COPY run.py ./
COPY pymedia ./pymedia
COPY libreelec/docker/docker-entrypoint.py /usr/local/bin/docker-entrypoint.py

VOLUME /data
EXPOSE 8420
# DLNA / UPnP discovery needs the container to share the host network (run with --network host)
HEALTHCHECK --interval=60s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/api/status' % os.environ.get('PYMEDIA_PORT','8420'), timeout=4)"

ENTRYPOINT ["python", "/usr/local/bin/docker-entrypoint.py"]
