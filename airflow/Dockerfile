FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
ENV AIRFLOW_HOME=/opt/airflow \
    PATH=/opt/ztrade/.venv/bin:$PATH \
    HF_HOME=/opt/airflow/models \
    UV_LINK_MODE=copy
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 50000 --create-home airflow && \
    mkdir -p /opt/airflow/logs /opt/airflow/ledger /opt/airflow/models && \
    chown -R airflow:airflow /opt/airflow
COPY --chown=airflow:airflow airflow/dags /opt/airflow/dags
WORKDIR /opt/airflow
# Build from the locked project without keeping a second copy of the source checkout.
RUN --mount=type=bind,source=.,target=/tmp/project \
    --mount=type=secret,id=build_ca \
    if [ -f /run/secrets/build_ca ]; then export SSL_CERT_FILE=/run/secrets/build_ca; fi && \
    cd /tmp/project && UV_PROJECT_ENVIRONMENT=/opt/ztrade/.venv \
    uv sync --locked --no-dev --no-editable --extra airflow --extra paper && uv cache clean
USER airflow
