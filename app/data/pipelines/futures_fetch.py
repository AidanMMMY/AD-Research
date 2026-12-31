"""Bound scheduled AKShare I/O in a short-lived, fetch-only process.

No SessionLocal, DB writes or task dispatch. Preserve each completed market
atomically so one stuck socket cannot discard other exchanges' data.
"""

import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import requests

DEADLINE = 240


def _save(directory: Path, exchange: str, frame: pd.DataFrame) -> None:
    # Preserve exchange-local calendar dates across serialization.
    if not frame.empty and "date" in frame:
        from app.data.pipelines.futures import _coerce_date

        frame = frame.copy()
        frame["date"] = frame["date"].map(_coerce_date)
    target = directory / exchange
    tmp = target.with_suffix(".part")
    frame.to_json(tmp, orient="split", index=False, date_format="iso", double_precision=15)
    tmp.replace(target)


def fetch(start: date, end: date) -> tuple[dict[str, pd.DataFrame], dict]:
    from app.data.pipelines.futures import _FUTURES_DAILY_EXCHANGES

    frames = {}
    status = "finished"
    with TemporaryDirectory(prefix="futures-") as directory:
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "app.data.pipelines.futures_fetch",
                    directory,
                    start.isoformat(),
                    end.isoformat(),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=DEADLINE,
                check=True,
            )
        except subprocess.TimeoutExpired:
            status = "deadline"
        except subprocess.CalledProcessError:
            status = "fetch_error"
        counts = {}
        for ex in (*_FUTURES_DAILY_EXCHANGES, "DCE"):
            path = Path(directory) / ex
            counts[ex] = None
            if not path.is_file():
                continue
            raw = json.loads(path.read_bytes())
            frame = pd.DataFrame(raw["data"], columns=raw["columns"])
            frames[ex] = frame
            counts[ex] = len(frame)
    return frames, {"fetch": status, "market_rows": counts}


def _main(directory: str, start: str, end: str) -> None:
    # AKShare internally creates requests sessions. Only this dedicated
    # interpreter is affected. HTTP settings in the web server stay intact.
    original = requests.Session.request

    def bounded(self, *args, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = (5, 15)
        return original(self, *args, **kwargs)

    from app.data.pipelines.futures import fetch_all_markets

    requests.Session.request = bounded
    try:
        fetch_all_markets(
            date.fromisoformat(start),
            date.fromisoformat(end),
            on_market=lambda ex, df: _save(Path(directory), ex, df),
        )
    finally:
        requests.Session.request = original


if __name__ == "__main__":
    _main(*sys.argv[1:])
