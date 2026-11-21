"""Exercise the installed entry point and its package resources outside the checkout."""

import subprocess
import sys
from pathlib import Path

ENTRY_POINT = str(Path(sys.executable).with_name("ztrade"))


def test_installed_cli(tmp_path):
    result = subprocess.run(
        [ENTRY_POINT, "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    for command in ("doctor", "demo", "run-once", "reconcile", "backfill", "replay"):
        assert command in result.stdout

    database = tmp_path / "ledger.sqlite"
    for _ in range(2):
        subprocess.run([ENTRY_POINT, "migrate", "--db", str(database)], cwd=tmp_path, check=True)
    assert database.stat().st_size > 0
