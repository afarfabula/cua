FROM debian:bookworm-slim AS engine-build
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/grid_duel_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s grid_duel_engine.c -o grid_duel_engine -lm
FROM python:3.11.11-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive DELIVERY_DB=/var/lib/delivery-ops/delivery.db DUEL_ENGINE=/opt/services/engine/grid_duel_engine PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk procps sqlite3 supervisor && rm -rf /var/lib/apt/lists/* && groupadd --system delivery-service && useradd --system --gid delivery-service --no-create-home --shell /usr/sbin/nologin delivery-service && useradd --create-home --shell /bin/bash agent && install -d -o root -g delivery-service -m 0770 /var/lib/delivery-ops && install -d -o root -g delivery-service -m 0750 /opt/services/engine && install -d -m 0700 /opt/services/clean_state && install -d -o agent -g delivery-service -m 2775 /workspace/output && mkdir -p /var/log/supervisor
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
RUN pip install --no-cache-dir fastapi==0.115.12 uvicorn==0.34.3 python-multipart==0.0.20 Pillow==11.2.1 playwright==1.50.0 && playwright install chromium --with-deps && chmod -R a+rX /opt/ms-playwright && rm -rf /var/lib/apt/lists/* /root/.cache
COPY --from=engine-build /build/grid_duel_engine /opt/services/engine/grid_duel_engine
COPY services/ /opt/services/
COPY seed/init_db.py /opt/services/init_db.py
COPY workspace_init/ /workspace/
COPY supervisord.conf /etc/supervisor/conf.d/delivery.conf
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chmod 0755 /usr/local/bin/entrypoint.sh /usr/local/bin/reset.sh && DELIVERY_DB=/opt/services/clean_state/delivery.db python /opt/services/init_db.py && cp /opt/services/clean_state/delivery.db /var/lib/delivery-ops/delivery.db && chown delivery-service:delivery-service /var/lib/delivery-ops/delivery.db && chmod 0660 /var/lib/delivery-ops/delivery.db && cp /opt/services/clean_state/delivery.db /var/lib/delivery-ops/baseline.db && chown root:root /var/lib/delivery-ops/baseline.db && chmod 0400 /var/lib/delivery-ops/baseline.db && printf '{"optimal_net_profit_cny":170}\n' > /opt/services/ground_truth.json && chown -R root:delivery-service /opt/services && chmod 0750 /opt/services /opt/services/engine /opt/services/engine/grid_duel_engine && chown delivery-service:delivery-service /opt/services/engine/grid_duel_engine && chown root:root /opt/services/ground_truth.json && chmod 0400 /opt/services/ground_truth.json && chmod 0600 /etc/supervisor/conf.d/delivery.conf && chown -R agent:agent /workspace && chown agent:delivery-service /workspace/output && chmod 2775 /workspace/output
WORKDIR /workspace
EXPOSE 8081 8082 8083
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
