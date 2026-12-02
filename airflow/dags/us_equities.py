"""Run the same account operations as the CLI with Airflow scheduling and logging."""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from airflow.exceptions import AirflowSkipException
from airflow.operators.python import PythonOperator

from airflow import DAG
from ztrade.settings import load_settings


def cycle(symbol, mode):
    from ztrade.app import run_once

    result = run_once(load_settings(), Path(os.environ["ZTRADE_DB"]), mode, symbol)
    logging.info("ztrade cycle %s", json.dumps(result, default=str))
    if result.get("status") == "closed":
        raise AirflowSkipException("US equity session closed")


def check_account():
    from ztrade.app import reconcile

    result = reconcile(load_settings(), Path(os.environ["ZTRADE_DB"]))
    logging.info("ztrade reconciliation %s", json.dumps(result, default=str))
    if not result["reconciled"]:
        raise RuntimeError("Account reconciliation requires attention")


mode = os.environ.get("ZTRADE_MODE", "demo")
if mode not in {"demo", "paper"}:
    raise ValueError("ZTRADE_MODE must be demo or paper")

settings = load_settings()
with DAG(
    "ztrade_us_equities",
    start_date=datetime(2025, 1, 1, tzinfo=timezone.utc),
    schedule=None if mode == "demo" else f"*/{settings.bar_minutes} * * * *",
    catchup=False,
    max_active_runs=1,
    max_active_tasks=1,
    is_paused_upon_creation=True,
    tags=["us-equities", mode],
) as dag:
    if mode == "demo":
        PythonOperator(
            task_id="tsla_demo",
            python_callable=cycle,
            op_kwargs={"symbol": "TSLA", "mode": "demo"},
            do_xcom_push=False,
        )
    else:
        account = PythonOperator(
            task_id="reconcile",
            python_callable=check_account,
            do_xcom_push=False,
        )
        for symbol in settings.universe:
            account >> PythonOperator(
                task_id=f"cycle_{symbol.lower()}",
                python_callable=cycle,
                op_kwargs={"symbol": symbol, "mode": "paper"},
                do_xcom_push=False,
                # Startup reconciliation gates entries. Continue checking protective exits.
                trigger_rule="all_done",
            )
