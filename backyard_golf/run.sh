#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
bashio::log.info "Starting Backyard Golf..."
cd /opt/backyard_golf || exit 1
exec python3 -m app
