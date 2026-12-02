#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd "$(dirname "$0")/.." && pwd)"
env_options=()
if [[ -f "$project_root/.env" ]]; then
    env_options=(--env-file "$project_root/.env")
fi
exec docker compose "${env_options[@]}" -f "$project_root/airflow/docker-compose.airflow.yml" up --build -d
