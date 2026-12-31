FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends bash ca-certificates coreutils jq \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY VERSION ./
COPY assets/arrporter-icon.png assets/
COPY scripts/ scripts/
COPY sonarr/ sonarr/
RUN chmod -R a+rX /app && ln -s config/arrporter.conf arrporter.conf && ln -s ../config/sonarr/filters.conf sonarr/filters.conf
ENV ARRPORTER_BIND=0.0.0.0
EXPOSE 8781
USER 99:100
ENTRYPOINT ["python3", "-IBu", "/app/sonarr/recovery_ui.py"]
