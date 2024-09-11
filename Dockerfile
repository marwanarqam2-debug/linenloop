# Linenloop container image.
#
# The builder installs from the committed lockfile (pip install -e ".[dev]") so
# the image contains exactly the dependency set CI tested. The runtime
# stage runs as a non-root user and keeps the database on a volume: the
# SQLite file is the business data, so it must outlive the container.

FROM python:3.12-slim AS builder
RUN pip install --no-cache-dir uv==0.5.11
WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
ENV UV_PROJECT_ENVIRONMENT=/opt/linenloop-venv
RUN uv sync --no-dev --frozen --no-editable

FROM python:3.12-slim AS runtime
RUN groupadd --gid 10001 linenloop \
    && useradd --uid 10001 --gid linenloop --home-dir /data linenloop \
    && mkdir -p /data \
    && chown linenloop:linenloop /data
COPY --from=builder /opt/linenloop-venv /opt/linenloop-venv
ENV PATH="/opt/linenloop-venv/bin:${PATH}" \
    LINENLOOP_DB=/data/linenloop.db \
    PYTHONUNBUFFERED=1
USER linenloop
VOLUME ["/data"]
# The health probe opens (and migrates) the database, so a green
# healthcheck also proves the volume is writable by the runtime user.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["linenloop", "health"]
ENTRYPOINT ["linenloop"]
CMD ["health"]
