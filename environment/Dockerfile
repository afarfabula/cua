FROM python:3.11.11-slim-bookworm AS builder
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY engine/meal_engine.c /build/meal_engine.c
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s /build/meal_engine.c -o /build/meal_engine

FROM python:3.11.11-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
ENV PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    HEALTH_CAMP_WORKSPACE=/workspace

RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
       ca-certificates curl procps sqlite3 supervisor socat fonts-noto-cjk \
    && pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" \
       fastapi==0.115.6 \
       uvicorn==0.34.0 \
       pydantic==2.10.4 \
       requests==2.32.3 \
       pillow==11.1.0 \
       numpy==2.2.3 \
       pytest==8.3.4 \
       python-multipart==0.0.20 \
       playwright==1.50.0 \
    && playwright install chromium --with-deps \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache \
    && useradd -m -s /bin/bash agent \
    && groupadd -f service \
    && useradd --system --gid service --home-dir /tmp healthcamp

COPY --from=builder /build/meal_engine /opt/services/engine/meal_engine
COPY services/ /opt/services/services/
COPY seed/init_db.py seed/history.json /opt/services/seed/
COPY supervisord.conf entrypoint.sh reset.sh /opt/services/
COPY workspace_init/ /opt/services/clean_state/workspace/

RUN chmod 0755 /opt/services/entrypoint.sh /opt/services/reset.sh \
    && chown root:service /opt/services && chmod 0750 /opt/services \
    && chown -R root:service /opt/services/services /opt/services/engine \
    && chmod 0750 /opt/services/services /opt/services/engine /opt/services/services/static \
    && chmod 0640 /opt/services/services/*.py /opt/services/services/static/* \
    && chmod 0750 /opt/services/engine/meal_engine \
    && mkdir -p /opt/services/clean_state/db /var/lib/health-camp /workspace \
    && python3 /opt/services/seed/init_db.py \
       --db /opt/services/clean_state/db/health_camp.db \
       --baseline /opt/services/baseline.db \
       --engine /opt/services/engine/meal_engine \
    && chown root:root /opt/services/baseline.db && chmod 0400 /opt/services/baseline.db \
    && chown -R root:root /opt/services/seed /opt/services/clean_state \
    && chmod 0700 /opt/services/seed /opt/services/clean_state \
    && chmod 0600 /opt/services/seed/* /opt/services/supervisord.conf \
    && /opt/services/reset.sh

WORKDIR /workspace
EXPOSE 8081 8082 8083 9222
ENTRYPOINT ["/opt/services/entrypoint.sh"]
CMD ["sleep", "infinity"]
