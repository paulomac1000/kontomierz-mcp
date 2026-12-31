FROM python:3.15.3-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS verified-artifacts

ARG EXPECTED_SOURCE_REVISION
SHELL ["/bin/sh", "-c"]

COPY dist/ /tmp/dist/
RUN test -n "$EXPECTED_SOURCE_REVISION" \
    && read -r ACTUAL_SOURCE_REVISION < /tmp/dist/SOURCE_REVISION \
    && test "$ACTUAL_SOURCE_REVISION" = "$EXPECTED_SOURCE_REVISION"

FROM python:3.15.3-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

ARG EXPECTED_SOURCE_REVISION

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN addgroup --system app && adduser --system --ingroup app --uid 10001 app
WORKDIR /app

COPY --from=verified-artifacts /tmp/dist/ /tmp/dist/
RUN cd /tmp/dist \
    && sha256sum --check SHA256SUMS \
    && python -m pip install --no-index --find-links wheelhouse --no-deps --only-binary=:all: --require-hashes -r runtime-linux-x64-py312.lock \
    && python -m pip install --no-index --no-deps kontomierz_mcp-*.whl \
    && rm -rf /tmp/dist

LABEL org.opencontainers.image.revision=$EXPECTED_SOURCE_REVISION

USER app
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 CMD ["python", "-m", "kontomierz_mcp.healthcheck"]
ENTRYPOINT ["kontomierz-mcp"]
