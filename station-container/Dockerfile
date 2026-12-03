ARG BIRDNET_IMAGE=ghcr.io/tphakala/birdnet-go@sha256:b1d332e82ca18ad5395d107421f30745a0d66a7a0e3a9b7be6b9c19ce5e70f0a

FROM debian:bookworm-slim AS python-base
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-pil python3-numpy tzdata && rm -rf /var/lib/apt/lists/*

FROM python-base AS unpack
COPY site.pyz /tmp/site.pyz
RUN python3 -m zipfile -e /tmp/site.pyz /opt/atlas

FROM python-base AS station
COPY --from=unpack /opt/atlas /opt/atlas
COPY station-oled /opt/station-oled
COPY bird-emoji /opt/bird-emoji
COPY regional-packs /opt/regional-packs
COPY labels.txt build.json /opt/
RUN groupadd -g 1000 atlas && useradd -m -u 1000 -g atlas atlas && install -d -o atlas -g atlas /profile
ENV HOME=/home/atlas XDG_CONFIG_HOME=/profile PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
USER 1000:1000
CMD ["python3", "/opt/atlas/server.py"]

FROM station AS oled
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3-venv python3-rpi.gpio python3-sysv-ipc iw && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv --system-site-packages /opt/oled && /opt/oled/bin/pip install --no-cache-dir adafruit-circuitpython-ssd1305==1.4.6
ENV PATH=/opt/oled/bin:${PATH}
USER 1000:1000

FROM ${BIRDNET_IMAGE} AS recorder
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-yaml && rm -rf /var/lib/apt/lists/*
COPY --from=unpack /opt/atlas/detector_settings.py /opt/atlas/station_status.py /opt/atlas/screen_preview.py /opt/atlas/detector-birds.json /opt/atlas/
COPY recorder.py recorder_config.py /opt/atlas/
RUN install -d -o 1000 -g 1000 /profile
ENV XDG_CONFIG_HOME=/profile PYTHONDONTWRITEBYTECODE=1
CMD ["python3", "/opt/atlas/recorder.py"]
