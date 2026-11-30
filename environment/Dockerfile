FROM debian:bookworm-slim AS engine-build
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/ad_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s ad_engine.c -o ad_engine -lm
FROM python:3.11.11-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive AD_DB_PATH=/var/lib/ad-ops/ad.db AD_ENGINE_BIN=/opt/services/engine/ad_engine AD_KEY_PATH=/var/lib/ad-ops/session.key PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl procps sqlite3 supervisor && rm -rf /var/lib/apt/lists/* && groupadd --system ad-service && useradd --system --gid ad-service --no-create-home --shell /usr/sbin/nologin ad-service && useradd --create-home --shell /bin/bash agent && install -d -o root -g ad-service -m 0770 /var/lib/ad-ops && install -d -o root -g ad-service -m 0750 /opt/services /opt/services/engine && install -d -o root -g root -m 0700 /opt/services/clean_state /opt/services/clean_state/db /opt/services/clean_state/workspace && install -d -o agent -g agent -m 0755 /workspace /workspace/output && mkdir -p /var/log/supervisor
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
RUN pip install --no-cache-dir --retries 5 --timeout 120 fastapi==0.115.12 uvicorn==0.34.3 python-multipart==0.0.20 Pillow==11.2.1 playwright==1.50.0 && playwright install chromium --with-deps && chmod -R a+rX /opt/ms-playwright && rm -rf /var/lib/apt/lists/* /root/.cache
COPY --from=engine-build /build/ad_engine /opt/services/engine/ad_engine
COPY services/ /opt/services/
COPY seed/init_db.py /opt/services/init_db.py
COPY workspace_init/ /workspace/
COPY supervisord.conf /etc/supervisor/conf.d/ad.conf
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/entrypoint.sh /usr/local/bin/reset.sh && chown -R root:ad-service /opt/services && chmod 0750 /opt/services /opt/services/engine /opt/services/engine/ad_engine && AD_DB_PATH=/opt/services/clean_state/db/ad.db python3 /opt/services/init_db.py && rm /opt/services/init_db.py && cp -a /workspace/. /opt/services/clean_state/workspace/ && cp -a /opt/services/clean_state/db/ad.db /var/lib/ad-ops/ad.db && chown root:ad-service /var/lib/ad-ops/ad.db && chmod 0660 /var/lib/ad-ops/ad.db && chown -R agent:agent /workspace && install -d -o agent -g ad-service -m 2775 /workspace/output && chmod 0600 /etc/supervisor/conf.d/ad.conf
WORKDIR /workspace
EXPOSE 8081 8082 8083
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
