FROM ghcr.io/home-assistant/base:latest

RUN apk add --no-cache python3

COPY server.py /app/server.py
COPY www /app/www

ENV PYTHONUNBUFFERED=1
CMD ["python3", "/app/server.py"]
