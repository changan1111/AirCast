FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
# Debian bookworm ships FFmpeg 5.1 (needs: bwdif, idet, concat, libx264, aac, mxf demuxer, fps_mode)
# fonts-noto-core: Noto Sans (Latin) + Noto Sans Tamil for lower-third graphics rendered with Pillow/raqm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tini fonts-noto-core \
    && rm -rf /var/lib/apt/lists/* \
    && ffmpeg -hide_banner -filters | grep -q " bwdif " && ffmpeg -hide_banner -encoders | grep -q libx264 \
    && test -f /usr/share/fonts/truetype/noto/NotoSans-Bold.ttf && test -f /usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin aircast \
    && mkdir -p /data/proxies /data/exports /data/tmp /data/thumbs /data/branding/assets /data/branding/cache && chown -R aircast:aircast /data
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt \
    && python -c "from PIL import features; assert features.check('raqm'), 'Pillow without raqm: Tamil shaping would be wrong'"
COPY app ./app
COPY migrations ./migrations
USER aircast
ENTRYPOINT ["tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
