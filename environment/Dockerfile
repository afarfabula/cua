FROM debian:bookworm-slim AS engine-build
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
COPY engine/clinic9_engine.c /build/clinic9_engine.c
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s /build/clinic9_engine.c -o /build/clinic9_engine

FROM python:3.11-slim-bookworm
ARG DEBIAN_MIRROR=http://mirrors.tuna.tsinghua.edu.cn
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/clinic9/browsers \
    CLINIC_DB=/var/lib/clinic9/clinic9.db \
    CLINIC_CLEAN_DB=/opt/clinic9/clean/clinic9.db \
    CLINIC_ENGINE=/opt/clinic9/bin/clinic9_engine \
    CLINIC_OUTPUT=/workspace/output
RUN sed -i "s|https\?://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk util-linux \
    && pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" fastapi==0.115.12 uvicorn==0.34.3 pydantic==2.12.0 numpy==1.26.4 playwright==1.50.0 \
    && PLAYWRIGHT_DOWNLOAD_HOST="$PLAYWRIGHT_DOWNLOAD_HOST" playwright install --with-deps chromium \
    && chmod -R a+rX /opt/clinic9/browsers \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --system clinicsvc \
    && useradd --system --gid clinicsvc --no-create-home --shell /usr/sbin/nologin clinicsvc \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -m 0750 -o root -g clinicsvc /opt/clinic9/bin \
    && install -d -m 0700 -o root -g root /opt/clinic9/clean \
    && install -d -m 0700 -o clinicsvc -g clinicsvc /var/lib/clinic9 \
    && install -d -m 0755 /workspace \
    && install -d -m 2770 -o agent -g clinicsvc /workspace/output
COPY --from=engine-build /build/clinic9_engine /opt/clinic9/bin/clinic9_engine
COPY services/ /opt/clinic9/services/
COPY workspace_init/README.md /workspace/README.md
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chown root:clinicsvc "$CLINIC_ENGINE" \
    && chmod 0750 "$CLINIC_ENGINE" \
    && chown -R root:clinicsvc /opt/clinic9/services \
    && chmod -R g=rX,o= /opt/clinic9/services \
    && python /opt/clinic9/services/clinic_store.py "$CLINIC_CLEAN_DB" \
    && chmod 0400 "$CLINIC_CLEAN_DB" \
    && install -o clinicsvc -g clinicsvc -m 0600 "$CLINIC_CLEAN_DB" "$CLINIC_DB" \
    && chown -R agent:agent /workspace \
    && chown agent:clinicsvc /workspace/output \
    && chmod 2770 /workspace/output \
    && chmod 0755 /usr/local/bin/entrypoint.sh \
    && chmod 0700 /usr/local/bin/reset.sh
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
