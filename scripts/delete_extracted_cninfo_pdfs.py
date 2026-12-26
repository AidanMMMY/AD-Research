"""Legacy command is now an inventory only. No flag enables deletion."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select
from sqlalchemy.orm import load_only

from app.core.database import SessionLocal
from app.models.cninfo_report import CninfoReport


def find_candidates(db):
    """Previously deletable cohort. No item is cleared for removal."""
    m = CninfoReport
    return list(
        db.scalars(
            select(m)
            .options(load_only(m.id, m.file_path))
            .where(
                m.extraction_status == "extracted",
                m.extracted_format == "md",
                m.md_path.is_not(None),
                m.file_path.is_not(None),
            )
            .order_by(m.id)
        )
    )


def purge(db, rows, execute=False):
    if execute:
        raise RuntimeError("Deletion disabled. Independent recovery and approval required.")
    metrics = {
        "candidates": len(rows),
        "deleted": 0,
        "bytes_freed": 0,
        "missing_file": 0,
        "observed_bytes": 0,
    }
    for row in rows:
        try:
            p = Path(row.file_path)
            if p.is_file() and not p.is_symlink():
                metrics["observed_bytes"] += p.stat().st_size
                continue
        except OSError:
            pass
        metrics["missing_file"] += 1
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="Disabled")
    if parser.parse_args().execute:
        parser.error("Removal disabled. No originals were changed.")
    with SessionLocal() as session:
        print(purge(session, find_candidates(session)))
