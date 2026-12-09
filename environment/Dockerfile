FROM debian:bookworm-slim AS engine-build
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY engine/recsys10_engine.c /build/recsys10_engine.c
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s /build/recsys10_engine.c -o /build/recsys10_engine

FROM python:3.12-slim-bookworm
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/recsys10/browsers \
    RECSYS10_ENGINE=/opt/recsys10/bin/recsys10_engine \
    RECSYS10_DB=/var/lib/recsys10/live.sqlite3 \
    RECSYS10_CLEAN_DB=/opt/recsys10/clean/clean.sqlite3 \
    RECSYS10_OUTPUT=/workspace/output \
    RECSYS10_ROOT=/workspace
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk util-linux \
    && pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" numpy==2.2.6 playwright==1.50.0 \
    && PLAYWRIGHT_DOWNLOAD_HOST="$PLAYWRIGHT_DOWNLOAD_HOST" playwright install --with-deps chromium \
    && chmod -R a+rX /opt/recsys10/browsers \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system recsys \
    && useradd --system --gid recsys --no-create-home --shell /usr/sbin/nologin recsys \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -m 0750 -o root -g recsys /opt/recsys10/bin \
    && install -d -m 0700 -o root -g root /opt/recsys10/clean \
    && install -d -m 0750 -o recsys -g recsys /var/lib/recsys10 \
    && install -d -m 0755 /workspace \
    && install -d -m 2770 -o agent -g recsys /workspace/output
COPY --from=engine-build /build/recsys10_engine /opt/recsys10/bin/recsys10_engine
COPY services/ /opt/recsys10/services/
COPY workspace_init/README.md /workspace/README.md
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chown root:recsys "$RECSYS10_ENGINE" \
    && chmod 0750 "$RECSYS10_ENGINE" \
    && chown -R root:recsys /opt/recsys10/services \
    && chmod -R g=rX,o= /opt/recsys10/services \
    && python /opt/recsys10/services/recsys10_store.py \
    && chmod 0400 "$RECSYS10_CLEAN_DB" \
    && install -o recsys -g recsys -m 0600 "$RECSYS10_CLEAN_DB" "$RECSYS10_DB" \
    && chown -R agent:agent /workspace \
    && chown agent:recsys /workspace/output \
    && chmod 2770 /workspace/output \
    && chmod 0755 /usr/local/bin/entrypoint.sh \
    && chmod 0700 /usr/local/bin/reset.sh
WORKDIR /workspace
EXPOSE 8081 8082
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
