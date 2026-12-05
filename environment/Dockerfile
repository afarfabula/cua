FROM debian:bookworm-slim AS engine-build
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/travel_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s travel_engine.c -o travel_engine

FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONPATH=/opt/services \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    TRAVEL_DB=/var/lib/travel-ops/travel.db \
    TRAVEL_ENGINE=/opt/services/engine/travel_engine \
    TRAVEL_OUTPUT=/workspace/output
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk procps sqlite3 util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system service \
    && useradd --system --gid service --no-create-home --shell /usr/sbin/nologin service \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -o root -g service -m 0750 /opt/services /opt/services/environment /opt/services/engine \
    && install -d -m 0700 /opt/services/clean_state /opt/services/clean_state/db \
    && install -d -o service -g service -m 0700 /var/lib/travel-ops \
    && install -d -o agent -g service -m 2770 /workspace/output
RUN pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" \
    fastapi==0.115.12 uvicorn==0.34.3 python-multipart==0.0.20 pydantic==2.12.0 \
    numpy==1.26.4 pillow==11.2.1 playwright==1.50.0 \
    && playwright install chromium --with-deps \
    && chmod -R a+rX /opt/ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache

COPY --from=engine-build /build/travel_engine /opt/services/engine/travel_engine
COPY services/ /opt/services/environment/services/
COPY seed/ /opt/services/environment/seed/
COPY workspace_init/ /workspace/
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chown -R root:service /opt/services/environment \
    && chown -R agent:agent /workspace \
    && chown agent:service /workspace/output \
    && chmod 2770 /workspace/output \
    && chmod 0755 /workspace /usr/local/bin/entrypoint.sh \
    && chmod 0700 /usr/local/bin/reset.sh \
    && chgrp service /opt/services/engine/travel_engine \
    && chmod 0750 /opt/services/engine/travel_engine \
    && python -m environment.seed.init_db /opt/services/clean_state/db/travel.db \
    && chmod 0400 /opt/services/clean_state/db/travel.db \
    && install -o service -g service -m 0600 /opt/services/clean_state/db/travel.db "$TRAVEL_DB"

WORKDIR /workspace
EXPOSE 8081 8082
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
