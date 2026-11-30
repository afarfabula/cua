FROM debian:bookworm-slim AS engine-build

ENV DEBIAN_FRONTEND=noninteractive
# bookworm-slim 不带 ca-certificates，HTTPS 镜像源会证书校验失败；
# apt 自带 Release 签名校验，HTTP 源不影响包完整性
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY engine/grid_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s grid_engine.c -o sim_engine -lm

FROM python:3.11.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    GRID_DB_PATH="/var/lib/grid-ops/grid.db" \
    BASELINE_DB_PATH="/var/lib/grid-ops/baseline.db" \
    TRUTH_PATH="/opt/services/ground_truth.json" \
    SIM_ENGINE_BIN="/opt/services/engine/sim_engine" \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ARG DEBIAN_MIRROR=https://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
       ca-certificates curl procps sqlite3 supervisor \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system grid-service \
    && useradd --system --gid grid-service --no-create-home --shell /usr/sbin/nologin grid-service \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -o root -g grid-service -m 0770 /var/lib/grid-ops \
    && install -d -o root -g grid-service -m 0750 /opt/services /opt/services/engine \
    && install -d -o root -g root -m 0700 /opt/services/clean_state \
         /opt/services/clean_state/workspace /opt/services/clean_state/db \
    && install -d -o agent -g agent -m 0755 /workspace /workspace/output \
    && mkdir -p /var/log/supervisor

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
RUN pip install --no-cache-dir --retries 5 --timeout 120 \
       fastapi==0.115.12 uvicorn==0.34.3 python-multipart==0.0.20 \
       Pillow==11.2.1 playwright==1.50.0 \
    && playwright install chromium --with-deps \
    && chmod -R a+rX /opt/ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache

COPY --from=engine-build /build/sim_engine /opt/services/engine/sim_engine
COPY services/ /opt/services/
COPY seed/init_db.py /opt/services/init_db.py
COPY workspace_init/ /workspace/
COPY supervisord.conf /etc/supervisor/conf.d/grid.conf
COPY entrypoint.sh reset.sh /usr/local/bin/

RUN chmod 0755 /usr/local/bin/entrypoint.sh /usr/local/bin/reset.sh \
    && chown -R root:grid-service /opt/services /opt/services/engine \
    && chmod 0750 /opt/services /opt/services/engine /opt/services/engine/sim_engine \
    && GRID_DB_PATH=/opt/services/clean_state/db/grid.db \
       BASELINE_DB_PATH=/opt/services/clean_state/db/baseline.db \
       python3 /opt/services/init_db.py \
    && rm -f /opt/services/clean_state/db/session.key /opt/services/init_db.py \
    && cp -a /workspace/. /opt/services/clean_state/workspace/ \
    && cp -a /opt/services/clean_state/db/grid.db /var/lib/grid-ops/grid.db \
    && cp -a /opt/services/clean_state/db/baseline.db /var/lib/grid-ops/baseline.db \
    && chown root:grid-service /var/lib/grid-ops/grid.db \
    && chmod 0660 /var/lib/grid-ops/grid.db \
    && chown root:root /var/lib/grid-ops/baseline.db \
    && chmod 0400 /var/lib/grid-ops/baseline.db \
    && chmod 0400 /opt/services/ground_truth.json \
    && chown -R agent:agent /workspace \
    && install -d -o agent -g grid-service -m 2775 /workspace/output \
    && chmod 0600 /etc/supervisor/conf.d/grid.conf

WORKDIR /workspace
EXPOSE 8081 8082 8083

# harbor 的 compose up --wait 只等容器 running，不等 entrypoint 的健康等待，
# agent 会在服务 bind 前被 exec 进容器（连接被拒）。HEALTHCHECK 让 --wait
# 阻塞到三个门户与 chromium 全部就绪后再放行 agent。
HEALTHCHECK --interval=2s --timeout=3s --retries=30 --start-period=30s \
    CMD curl -fsS http://127.0.0.1:8081/health >/dev/null \
    && curl -fsS http://127.0.0.1:8082/health >/dev/null \
    && curl -fsS http://127.0.0.1:8083/health >/dev/null \
    && curl -fsS http://127.0.0.1:9222/json/version >/dev/null \
    || exit 1

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
