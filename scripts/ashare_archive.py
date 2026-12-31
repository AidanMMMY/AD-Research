"""ECS operator entry. Defaults to read only; no scheduling on migration or import."""

import argparse
import json

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import SessionLocal
from app.scheduler_jobs.ashare_archive import run_once
from app.services.ashare_archive import CONTROL, PILOT, Batch, seed


def status():
    with SessionLocal() as db:
        counts = db.execute(
            select(Batch.state, func.count(), func.count(func.distinct(Batch.code)))
            .where(Batch.batch != CONTROL)
            .group_by(Batch.state)
        ).all()
        ctrl = db.get(Batch, CONTROL)
        canary = db.get(Batch, PILOT)
        return {
            "state": ctrl.state if ctrl else "inactive",
            "counts": {s: {"slices": n, "symbols": m} for s, n, m in counts},
            "pilot": (
                None
                if not canary
                else {
                    "state": canary.state,
                    "attempts": canary.attempts,
                    "sha256": canary.sha256,
                    **{
                        k: (canary.receipt or {}).get(k)
                        for k in ("bars", "history", "funds", "reason")
                    },
                }
            ),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", nargs="?", choices=("status", "pilot", "enable", "once"), default="status"
    )
    parser.add_argument(
        "--resume-amount", metavar="BATCH", help="Revalidate one held snapshot offline"
    )
    args = parser.parse_args()
    action = args.action
    if args.resume_amount is not None and action != "once":
        parser.error("--resume-amount requires once")
    if action in ("pilot", "enable"):
        with SessionLocal.begin() as db:
            print(json.dumps(seed(db, pilot_only=action == "pilot")))
    if action == "once":
        print(json.dumps(run_once(operator=True, resume_amount=args.resume_amount)))
    print(json.dumps(status()))


if __name__ == "__main__":
    try:
        main()
    except (SQLAlchemyError, ValueError) as exc:
        raise SystemExit("Archive operation refused: " + type(exc).__name__) from None
