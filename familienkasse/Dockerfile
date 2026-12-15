FROM ghcr.io/home-assistant/base:latest

RUN apk add --no-cache python3 tzdata

COPY server.py /app/server.py
COPY www /app/www

ENV PYTHONUNBUFFERED=1
# Direkt starten statt ueber s6-overlay, damit SUPERVISOR_TOKEN und TZ erhalten bleiben
ENTRYPOINT ["python3", "/app/server.py"]
CMD []
