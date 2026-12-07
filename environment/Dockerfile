FROM debian:bookworm-slim AS engine-build
ENV DEBIAN_FRONTEND=noninteractive
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/fraud_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s fraud_engine.c -o fraud_engine

FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONPATH=/opt/fraud \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    FRAUD_DB=/var/lib/fraud/fraud.db \
    FRAUD_CLEAN_DB=/opt/fraud/clean/fraud.db \
    FRAUD_ENGINE=/opt/fraud/bin/fraud_engine \
    FRAUD_OUTPUT=/workspace/output
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk procps sqlite3 util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system fraudsvc \
    && useradd --system --gid fraudsvc --no-create-home --shell /usr/sbin/nologin fraudsvc \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -o root -g fraudsvc -m 0750 /opt/fraud /opt/fraud/environment /opt/fraud/bin \
    && install -d -o root -g root -m 0700 /opt/fraud/clean \
    && install -d -o fraudsvc -g fraudsvc -m 0700 /var/lib/fraud \
    && install -d -o agent -g fraudsvc -m 2770 /workspace/output
RUN pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" \
    fastapi==0.115.12 uvicorn==0.34.3 python-multipart==0.0.20 pydantic==2.12.0 \
    numpy==1.26.4 pillow==11.2.1 playwright==1.50.0 \
    && playwright install chromium --with-deps \
    && chmod -R a+rX /opt/ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache

COPY --from=engine-build /build/fraud_engine /opt/fraud/bin/fraud_engine
COPY services/ /opt/fraud/environment/services/
COPY seed/ /opt/fraud/environment/seed/
COPY workspace_init/ /workspace/
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chown -R root:fraudsvc /opt/fraud/environment \
    && chmod -R o-rwx /opt/fraud/environment \
    && chown -R agent:agent /workspace \
    && chown agent:fraudsvc /workspace/output \
    && chmod 2770 /workspace/output \
    && chmod 0755 /workspace /usr/local/bin/entrypoint.sh \
    && chmod 0700 /usr/local/bin/reset.sh \
    && chgrp fraudsvc /opt/fraud/bin/fraud_engine \
    && chmod 0750 /opt/fraud/bin/fraud_engine \
    && python -m environment.seed.init_db "$FRAUD_CLEAN_DB" \
    && chmod 0400 "$FRAUD_CLEAN_DB" \
    && install -o fraudsvc -g fraudsvc -m 0600 "$FRAUD_CLEAN_DB" "$FRAUD_DB"

WORKDIR /workspace
EXPOSE 8081 8082 8083
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
