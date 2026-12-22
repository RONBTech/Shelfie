# Shelfie in one container.  docker compose up -d --build   (see docs/docker.md)
FROM python:3.12-slim
ARG WITH_AI=off
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY selfhost/requirements.txt selfhost/requirements-ai.txt /tmp/
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
 && if [ "$WITH_AI" = "on" ]; then \
      pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
   && pip install --no-cache-dir -r /tmp/requirements-ai.txt; fi
COPY . /app
ENV SHELFIE_DATA=/data SHELFIE_AI=${WITH_AI} SHELFIE_PORT=8000
WORKDIR /app/selfhost
VOLUME /data
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "devserver.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
