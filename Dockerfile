FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/Xelator23/ArrPorter" \
      org.opencontainers.image.title="ArrPorter" \
      org.opencontainers.image.description="ArrPorter Web UI, Radarr and Sonarr import scripts and cleanup"
RUN apt-get update && apt-get install -y --no-install-recommends bash ca-certificates coreutils jq \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY VERSION ./
COPY assets/arrporter-icon.png assets/arrporter-logo.png assets/
COPY scripts/ scripts/
COPY radarr/ radarr/
COPY sonarr/ sonarr/
COPY upload_cleanup/ upload_cleanup/
RUN chmod -R a+rX /app && ln -s config/arrporter.conf arrporter.conf && ln -s ../config/sonarr/filters.conf sonarr/filters.conf
ENV ARRPORTER_BIND=0.0.0.0
EXPOSE 8781
USER 99:100
ENTRYPOINT ["/bin/bash", "/app/scripts/docker-entrypoint.sh"]
