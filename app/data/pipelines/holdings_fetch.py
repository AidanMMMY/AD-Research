"""Isolate provider I/O from the scheduler. Only the parent has a database session."""

import json
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import requests

# A healthy run generally reaches the last fallback in under five minutes.
# Stay well below the 2h lease and stale-record cleanup threshold.
DEADLINE = 1200
STAGES = ("eastmoney_f10", "tushare", "cninfo", "akshare")


def _save(root: Path, stage: str, frames: list[pd.DataFrame]) -> None:
    """Publish whole provider stages only. Preserve codes, precision and explicit dates."""
    rows = []
    for frame in frames:
        for record in frame.to_dict("records"):
            for key, value in record.items():
                if pd.isna(value):
                    record[key] = None
                elif isinstance(value, datetime):
                    record[key] = value.date().isoformat()
                elif isinstance(value, date):
                    record[key] = value.isoformat()
            rows.append(record)
    tmp = root / (stage + ".part")
    tmp.write_text(json.dumps(rows, allow_nan=False), encoding="utf-8")
    tmp.replace(root / stage)


def fetch(codes: list[str]) -> tuple[pd.DataFrame, dict]:
    with TemporaryDirectory(prefix="holdings-") as directory:
        root = Path(directory)
        (root / "codes").write_text(json.dumps(codes), encoding="utf-8")
        status = "finished"
        try:
            subprocess.run(
                [sys.executable, "-m", "app.data.pipelines.holdings_fetch", directory],
                timeout=DEADLINE,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            status = "deadline"
        except subprocess.CalledProcessError:
            status = "fetch_error"
        allowed = set(codes)
        frames = []
        counts = {}
        for stage in STAGES:
            path = root / stage
            if not path.is_file():
                if status == "finished":
                    status = "incomplete"
                break
            rows = json.loads(path.read_bytes())
            if not isinstance(rows, list) or any(
                row.get("source") != stage or row.get("etf_code") not in allowed for row in rows
            ):
                raise ValueError("Unexpected holdings stage or fund")
            counts[stage] = len(rows)
            if rows:
                frames.append(pd.DataFrame(rows))
        info = {"fetch": status, "stage_rows": counts, "eligible": len(allowed)}
        if len(counts) < len(STAGES):
            info["unfinished_stage"] = STAGES[len(counts)]
        if (root / "bulk_error").exists():
            info["bulk_error"] = True
        return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), info


def _main(directory: str) -> None:
    from app.data.pipelines.etf_holdings import ETFHoldingsPipeline

    root = Path(directory)
    codes = json.loads((root / "codes").read_bytes())
    original = requests.Session.request

    def bounded(self, *args, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = (5, 15)
        return original(self, *args, **kwargs)

    requests.Session.request = bounded
    try:
        collector = ETFHoldingsPipeline(None)
        _, error = collector.collect(codes, lambda stage, frames: _save(root, stage, frames))
        if error:
            (root / "bulk_error").touch()
    finally:
        requests.Session.request = original


if __name__ == "__main__":
    _main(sys.argv[1])
