FROM debian:bookworm-slim AS engine-build
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/hotel_revpar_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s hotel_revpar_engine.c -o hotel_revpar_engine -lm

FROM python:3.11.11-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive \
    HOTEL_DB=/var/lib/hotel-ops/hotel.db \
    HOTEL_ENGINE=/opt/services/engine/hotel_revpar_engine \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk procps sqlite3 supervisor \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system hotel-service \
    && useradd --system --gid hotel-service --no-create-home --shell /usr/sbin/nologin hotel-service \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -o root -g hotel-service -m 0770 /var/lib/hotel-ops \
    && install -d -o root -g hotel-service -m 0750 /opt/services/engine \
    && install -d -m 0700 /opt/hotel-clean \
    && install -d -o agent -g hotel-service -m 2775 /workspace/output \
    && mkdir -p /var/log/supervisor
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
RUN pip install --no-cache-dir fastapi==0.115.12 uvicorn==0.34.3 python-multipart==0.0.20 Pillow==11.2.1 numpy==1.26.4 scipy==1.14.1 playwright==1.50.0 \
    && playwright install chromium --with-deps \
    && chmod -R a+rX /opt/ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache
COPY --from=engine-build /build/hotel_revpar_engine /opt/services/engine/hotel_revpar_engine
COPY services/ /opt/services/
COPY seed/ /opt/seed/
COPY workspace_init/ /workspace/
COPY supervisord.conf /etc/supervisor/conf.d/hotel.conf
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN python /opt/seed/render_heatmap.py && python /opt/seed/build_history.py \
    && PYTHONPATH=/opt/services HOTEL_DB=/opt/hotel-clean/hotel.db python -c 'from ledger import init; init()' \
    && install -o hotel-service -g hotel-service -m 0660 /opt/hotel-clean/hotel.db "$HOTEL_DB" \
    && install -m 0400 /opt/hotel-clean/hotel.db /var/lib/hotel-ops/baseline.db \
    && chown -R root:hotel-service /opt/services \
    && chown -R agent:agent /workspace \
    && chown agent:hotel-service /workspace/output \
    && chmod 2775 /workspace/output \
    && chmod 0750 /opt/services /opt/services/engine /opt/services/engine/hotel_revpar_engine \
    && chmod 0700 /opt/seed /usr/local/bin/reset.sh \
    && chmod 0755 /usr/local/bin/entrypoint.sh \
    && chmod 0600 /etc/supervisor/conf.d/hotel.conf
WORKDIR /workspace
EXPOSE 8081 8082 8083
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
