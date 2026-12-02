FROM debian:bookworm-slim AS engine-build
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/smt_bom_engine.c ./
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s smt_bom_engine.c -o smt_bom_engine -lm

FROM python:3.11.11-slim-bookworm
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ENV PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
    PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright \
    PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    PYTHONPATH=/opt/services \
    PYTHONUTF8=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SMT_ENGINE=/opt/services/engine/smt_bom_engine \
    SMT_DB=/var/lib/smt-ops/smt.db \
    SMT_PORTAL_PASSWORD=SmtLock!2026
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates fonts-noto-cjk sqlite3 supervisor curl procps \
    && pip install --no-cache-dir fastapi==0.115.6 uvicorn==0.34.0 starlette==0.41.3 python-multipart==0.0.20 Pillow==11.0.0 numpy==2.1.3 scipy==1.14.1 playwright==1.51.0 \
    && playwright install --with-deps chromium \
    && chmod -R a+rX /opt/playwright \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system smt-service \
    && useradd --system --gid smt-service --home-dir /var/lib/smt-ops smt-service \
    && groupadd agent && useradd --create-home --gid agent --shell /bin/bash agent \
    && install -d -m 0770 -o root -g smt-service /var/lib/smt-ops \
    && install -d -m 0750 -o root -g smt-service /opt/services /opt/services/engine \
    && install -d -m 0700 -o root -g root /opt/services/clean_state \
    && install -d -m 0755 -o root -g root /var/log/supervisor \
    && install -d -m 2775 -o smt-service -g agent /workspace/output \
    && install -d -m 0755 -o agent -g agent /logs/agent/browser
WORKDIR /opt/services
COPY --from=engine-build --chown=root:smt-service --chmod=0750 /build/smt_bom_engine /opt/services/engine/smt_bom_engine
COPY --chown=root:smt-service services/ /opt/services/environment/services/
COPY --chown=root:smt-service seed/ /opt/services/environment/seed/
COPY --chown=agent:agent workspace_init/ /workspace/
COPY --chmod=0755 entrypoint.sh reset.sh /usr/local/bin/
COPY supervisord.conf /etc/supervisord.conf
RUN python -m environment.seed.build_state /opt/services/clean_state/baseline.db /opt/services/clean_state/ground_truth.json \
    && chmod 0400 /opt/services/clean_state/baseline.db /opt/services/clean_state/ground_truth.json \
    && install -m 0660 -o smt-service -g smt-service /opt/services/clean_state/baseline.db /var/lib/smt-ops/smt.db \
    && chmod 0600 /etc/supervisord.conf
WORKDIR /workspace
EXPOSE 8081 8082 8083 9222
HEALTHCHECK --interval=2s --timeout=5s --start-period=5s --retries=15 \
    CMD curl --silent --fail --max-time 1 http://127.0.0.1:8081/health \
    && curl --silent --fail --max-time 1 http://127.0.0.1:8082/health \
    && curl --silent --fail --max-time 1 http://127.0.0.1:8083/health \
    && curl --silent --fail --max-time 1 http://127.0.0.1:9222/json/version
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
