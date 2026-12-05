FROM node:22.23.5-bookworm-slim AS webos-cli
RUN npm install --global --no-audit --no-fund @webos-tools/cli@3.2.6

FROM python:3.12.16-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/home/app
RUN apt-get update && apt-get install -y --no-install-recommends \
    openssh-client ca-certificates && rm -rf /var/lib/apt/lists/*
COPY --from=webos-cli /usr/local/bin/node /usr/local/bin/node
COPY --from=webos-cli /usr/local/lib/node_modules/@webos-tools/cli /opt/webos-cli
RUN for command in ares-device ares-install ares-launch ares-setup-device; do \
    ln -s "/opt/webos-cli/bin/$command.js" "/usr/local/bin/$command"; \
    done \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
    && mkdir -p /home/app/.ssh /home/app/.webos/tv \
    && chown -R app:app /home/app
WORKDIR /app
COPY requirements.lock pyproject.toml ./
COPY src/ ./src/
RUN pip install --no-cache-dir setuptools==80.9.0 \
    && pip install --no-cache-dir -r requirements.lock \
    && pip install --no-cache-dir --no-build-isolation --no-deps .
USER 10001:10001
EXPOSE 18096
CMD ["python", "-m", "lg_tv_manager.bootstrap"]
