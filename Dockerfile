# Deno is the JavaScript runtime yt-dlp needs to read YouTube.
FROM denoland/deno:bin AS deno

FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg fonts-droid-fallback && rm -rf /var/lib/apt/lists/*
COPY --from=deno /deno /usr/local/bin/deno
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
ENV RECORDHOLE_DB=/data/recordhole.db
VOLUME /data
EXPOSE 8077
# YouTube changes often and yt-dlp keeps up, so refresh it on every start (fails quietly if offline).
CMD ["sh", "-c", "pip install -q -U 'yt-dlp[default]' >/dev/null 2>&1 || true; exec uvicorn app.main:app --host 0.0.0.0 --port 8077 --timeout-graceful-shutdown 3"]
