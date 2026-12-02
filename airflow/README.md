# Run the baseline with Airflow

From the repository root, run:

```sh
./airflow/start-airflow.sh
docker compose -f airflow/docker-compose.airflow.yml ps -a
docker compose -f airflow/docker-compose.airflow.yml exec airflow-webserver airflow users create \
  --username operator --firstname Ztrade --lastname Operator --role Admin --email operator@localhost
```

Choose a password at the prompt. The UI listens on <http://127.0.0.1:8080>. In demo mode, unpause and manually trigger `ztrade_us_equities`. The `tsla_demo` task runs the offline fixture through the application and writes the result to its Airflow task log. The application image includes its wheel, the locked dependencies for Airflow and paper trading, and the DAG. Image creation needs network access. Offline demo execution needs only the completed image.

`airflow-init` migrates PostgreSQL metadata with `airflow db migrate`. The independent `trading-init` service runs `ztrade migrate` on the account ledger in the `equity-ledger` volume. Scheduler and webserver start after both migrations complete. These volumes are distinct from the previous stack's database volumes. Use one Compose project on one host for each paper account.

## Paper operation

Follow the controlled paper validation in the project README before enabling scheduled execution. Put the variables below in the repository root's `.env`. The start script passes that file to Compose explicitly.

| Variable | Purpose |
| --- | --- |
| `ZTRADE_MODE` | Defaults to `demo`. Set to `paper` for paper account operations. |
| `ZTRADE_HOST_CONFIG` | Optional absolute host path to your TOML configuration. Compose mounts it read-only at `/opt/airflow/config/baseline.toml`. Defaults to the tracked `ztrade/baseline.toml`. |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Paper account credentials. |
| `ALPACA_BASE_URL` | `https://paper-api.alpaca.markets` |
| `ALPACA_PAPER_ACCOUNT_ID` | Alpaca account UUID (`id`). |

Pause the DAG before switching modes. Re-run the start script to recreate services with the changed environment, inspect the DAG, and unpause when ready. The paper DAG reconciles every configured bar interval, including outside trading hours. A cycle runs for each configured equity using the same service as the CLI. The application checks the exchange calendar and closed-session cycles skip. Tasks run serially and historical intervals are never scheduled for catch-up. A fresh model cache needs access to Hugging Face on first inference. The cache persists in the `finbert-cache` volume.

## Diagnostics

```sh
docker compose -f airflow/docker-compose.airflow.yml logs airflow-init trading-init
docker compose -f airflow/docker-compose.airflow.yml exec airflow-scheduler airflow dags list-import-errors
docker compose -f airflow/docker-compose.airflow.yml exec airflow-scheduler ztrade doctor
docker compose -f airflow/docker-compose.airflow.yml down
```

Inspect a failed symbol's task log for coverage, data quality and reconciliation. Pause the DAG to stop scheduling further work. Stopping the scheduler also stops its periodic protective-exit checks. Manage outstanding orders and positions in the paper account during downtime. Plain `down` preserves the volumes.

If a build runs behind a TLS-inspecting proxy, provide its trusted CA bundle to the build. BuildKit mounts the bundle for dependency installation only. For example, on Linux with the corporate root already installed:

```sh
docker build -f airflow/Dockerfile -t ztrade-airflow:local \
  --secret id=build_ca,src=/etc/ssl/certs/ca-certificates.crt .
docker compose --env-file .env -f airflow/docker-compose.airflow.yml up --no-build -d
```

A mounted TOML file must be readable by the container user (UID 50000). Keep credentials in the environment.
