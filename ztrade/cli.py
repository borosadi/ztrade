"""Console entry points. All state-changing operations delegate to application services."""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime
from importlib import metadata, util
from pathlib import Path

from ztrade.app import backfill, reconcile, run_once, utc_now
from ztrade.calendar import is_open, utc
from ztrade.replay import replay, replay_recording
from ztrade.settings import load_settings
from ztrade.storage import database, migrate


def instant(value):
    try:
        return utc(datetime.fromisoformat(value))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use an ISO timestamp with UTC offset") from exc


def parser():
    cli = argparse.ArgumentParser(
        prog="ztrade", description="US equity research and paper execution"
    )
    commands = cli.add_subparsers(dest="command", required=True)
    for command in (
        "migrate",
        "doctor",
        "demo",
        "replay",
        "backfill",
        "run-once",
        "reconcile",
        "cancel",
        "coverage",
    ):
        sub = commands.add_parser(command)
        sub.add_argument("--config", type=Path, help="Explicit TOML settings path")
        if command not in ("demo", "replay"):
            sub.add_argument(
                "--db",
                type=Path,
                default=Path(
                    os.getenv("ZTRADE_DB", str(Path.home() / ".local/share/ztrade/paper.sqlite3"))
                ),
            )
        if command == "replay":
            group = sub.add_mutually_exclusive_group()
            group.add_argument("--fixture", type=Path)
            group.add_argument("--recording", type=Path)
            sub.add_argument("--start", type=instant)
            sub.add_argument("--end", type=instant)
            sub.add_argument("--db", type=Path, help="Create a new, isolated replay ledger")
        if command in ("backfill", "run-once", "replay"):
            sub.add_argument("--symbol", default="TSLA")
        if command == "backfill":
            sub.add_argument("--start", required=True, type=instant)
            sub.add_argument("--end", required=True, type=instant)
        if command == "run-once":
            sub.add_argument("--mode", choices=("demo", "paper"), default="demo")
        if command in ("reconcile", "cancel"):
            sub.add_argument("--mode", choices=("paper",), required=True)
        if command == "cancel":
            sub.add_argument("--client-order-id", required=True)
    return cli


def dispatch(args):
    settings = load_settings(args.config)
    if args.command == "migrate":
        with database(args.db, create=True) as conn:
            migrate(conn)
        return {"database": str(args.db.resolve()), "schema": 1}
    if args.command == "doctor":
        state = "migration_required"
        if args.db.is_file():
            with database(args.db):
                state = "ready"
        return {
            "version": metadata.version("ztrade"),
            "config_hash": settings.config_hash,
            "database": str(args.db.resolve()),
            "schema": state,
            "universe": settings.universe,
            "session_open": is_open(utc_now()),
            "feed": settings.feed,
            "paper_dependencies_installed": all(
                util.find_spec(p) for p in ("transformers", "torch")
            ),
            "paper_environment_present": all(
                os.getenv(k)
                for k in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY", "ALPACA_PAPER_ACCOUNT_ID")
            ),
        }
    if args.command == "demo":
        return replay(settings)
    if args.command == "replay":
        if args.recording:
            return replay_recording(
                settings, args.recording, args.symbol, args.start, args.end, args.db
            )
        if args.start or args.end or args.symbol != "TSLA":
            raise ValueError("Use --recording for symbol and time range selection")
        return replay(settings, args.fixture, args.db)
    if args.command == "backfill":
        return backfill(settings, args.db, args.symbol, args.start, args.end)
    if args.command == "run-once":
        return run_once(settings, args.db, args.mode, args.symbol)
    if args.command == "reconcile":
        return reconcile(settings, args.db)
    if args.command == "coverage":
        from ztrade.sentiment import FinBERTAnalyzer, news_evidence

        with database(args.db) as conn:
            return {
                symbol: news_evidence(
                    conn,
                    symbol,
                    utc_now(),
                    classifier=FinBERTAnalyzer(),
                    lookback_hours=settings.news_lookback_hours,
                    max_age_hours=settings.news_max_age_hours,
                    min_documents=settings.min_news_count,
                ).model_dump(mode="json")
                for symbol in settings.universe
            }
    from ztrade.broker import PaperBroker, cancel_paper, reconcile_paper
    from ztrade.ledger import Ledger

    with database(args.db) as conn:
        ledger, broker = Ledger(conn, mode="paper"), PaperBroker.from_env()
        reconcile_paper(ledger, broker)
        cancel_paper(ledger, broker, args.client_order_id)
        reconcile_paper(ledger, broker)
        return ledger.status()


def main():
    args = parser().parse_args()
    try:
        result = dispatch(args)
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    except Exception as exc:
        # External SDKs may include request metadata in their exception text.
        print(json.dumps({"error": type(exc).__name__, "command": args.command}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, allow_nan=False))
    if args.command == "backfill" and result["news_acquisition"] != "observed":
        return 1
    if args.command == "reconcile" and not result["reconciled"]:
        return 1
    return 0
