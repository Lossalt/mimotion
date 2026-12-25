FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY web/requirements.txt /app/web/requirements.txt
RUN pip install --no-cache-dir -r /app/web/requirements.txt

# 上游 util（zepp_helper / aes_help）与 Web 应用一起放入镜像。
COPY util /app/util
COPY web /app/web

RUN mkdir -p /data

EXPOSE 8788

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8788/healthz', timeout=3)"]

# 单进程运行：限流与账号锁都在进程内，不要加 --workers。
CMD ["uvicorn", "web.app:app", "--host", "0.0.0.0", "--port", "8788"]
