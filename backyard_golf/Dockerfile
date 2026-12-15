# Multi-arch base image (aarch64 for the Raspberry Pi 5, amd64 for testing).
FROM ghcr.io/home-assistant/base-python:3.13-alpine3.22

LABEL io.hass.type="addon" \
      io.hass.name="Backyard Golf" \
      io.hass.description="Backyard putting competition with live leaderboard" \
      org.opencontainers.image.title="Backyard Golf" \
      org.opencontainers.image.source="https://github.com/birkler/homeassistant_backyard_golf_putting_leaderboard"

# DejaVu fonts for the rendered leaderboard image.
RUN apk add --no-cache font-dejavu

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

WORKDIR /opt/backyard_golf
COPY app ./app
COPY run.sh /run.sh
RUN chmod a+x /run.sh

CMD ["/run.sh"]
