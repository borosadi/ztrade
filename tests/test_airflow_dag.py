"""Parse both DAG configurations using the Airflow scheduler's loader."""

import socket
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pytest


@pytest.mark.airflow
@pytest.mark.parametrize("mode", ["demo", "paper", "live"])
def test_dag_import(monkeypatch, tmp_path, mode):
    monkeypatch.setenv("AIRFLOW_HOME", str(tmp_path))
    monkeypatch.setenv("AIRFLOW__CORE__LOAD_EXAMPLES", "false")
    monkeypatch.setenv("ZTRADE_MODE", mode)
    monkeypatch.delenv("ZTRADE_CONFIG", raising=False)
    try:
        version("apache-airflow")
    except PackageNotFoundError:
        pytest.skip("Install the airflow extra to check scheduler imports")
    from airflow.models import DagBag

    attempted_connections = []

    def block_network(sock, address):
        attempted_connections.append(address)
        raise AssertionError("DAG parsing attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", block_network)
    folder = Path(__file__).resolve().parents[1] / "airflow" / "dags"
    bag = DagBag(str(folder), include_examples=False)
    assert not attempted_connections
    if mode == "live":
        assert any("ZTRADE_MODE" in message for message in bag.import_errors.values())
        assert not bag.dags
        return

    assert not bag.import_errors
    assert set(bag.dags) == {"ztrade_us_equities"}
    dag = bag.dags["ztrade_us_equities"]
    expected = (
        {"tsla_demo"}
        if mode == "demo"
        else {"reconcile", "cycle_tsla", "cycle_pltr", "cycle_net", "cycle_ddog"}
    )
    assert set(dag.task_ids) == expected
