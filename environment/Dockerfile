FROM debian:bookworm-slim AS engine-build
ARG DEBIAN_MIRROR=http://mirrors.aliyun.com
RUN sed -i "s|http://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY engine/course_engine.c .
RUN gcc -std=c99 -O2 -Wall -Wextra -Werror -s course_engine.c -o course_engine

FROM python:3.12-slim-bookworm
ARG DEBIAN_MIRROR=http://mirrors.aliyun.com
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple
ARG PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
ENV PYTHONPATH=/opt/enroll \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    ENROLL_DB=/var/lib/enroll/enrollment.db \
    ENROLL_CLEAN_DB=/opt/enroll/clean/enrollment.db \
    ENROLL_ENGINE=/opt/enroll/bin/course_engine \
    ENROLL_OUTPUT=/workspace/output
RUN sed -i "s|http://deb.debian.org|${DEBIAN_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl fonts-noto-cjk util-linux \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system enrollsvc \
    && useradd --system --gid enrollsvc --no-create-home --shell /usr/sbin/nologin enrollsvc \
    && useradd --create-home --shell /bin/bash agent \
    && install -d -o root -g enrollsvc -m 0750 /opt/enroll /opt/enroll/environment /opt/enroll/bin \
    && install -d -o root -g root -m 0700 /opt/enroll/clean \
    && install -d -o enrollsvc -g enrollsvc -m 0700 /var/lib/enroll \
    && install -d -o agent -g enrollsvc -m 2770 /workspace/output
RUN pip install --no-cache-dir --retries 5 --timeout 120 --index-url "$PIP_INDEX_URL" \
    fastapi==0.115.12 uvicorn==0.34.3 pydantic==2.12.0 numpy==1.26.4 playwright==1.50.0 \
    && PLAYWRIGHT_DOWNLOAD_HOST="$PLAYWRIGHT_DOWNLOAD_HOST" playwright install --with-deps chromium \
    && chmod -R a+rX /opt/ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.cache

COPY --from=engine-build /build/course_engine /opt/enroll/bin/course_engine
COPY services/ /opt/enroll/environment/services/
COPY seed/ /opt/enroll/environment/seed/
COPY workspace_init/ /workspace/
COPY entrypoint.sh reset.sh /usr/local/bin/
RUN chown -R root:enrollsvc /opt/enroll/environment \
    && chmod -R o-rwx /opt/enroll/environment \
    && chown -R agent:agent /workspace \
    && chown agent:enrollsvc /workspace/output \
    && chmod 2770 /workspace/output \
    && chmod 0755 /workspace /usr/local/bin/entrypoint.sh \
    && chmod 0700 /usr/local/bin/reset.sh \
    && chgrp enrollsvc /opt/enroll/bin/course_engine \
    && chmod 0750 /opt/enroll/bin/course_engine \
    && python -m environment.seed.init_db "$ENROLL_CLEAN_DB" \
    && chmod 0400 "$ENROLL_CLEAN_DB" \
    && install -o enrollsvc -g enrollsvc -m 0600 "$ENROLL_CLEAN_DB" "$ENROLL_DB"

WORKDIR /workspace
EXPOSE 8081 8082 8083
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["sleep", "infinity"]
