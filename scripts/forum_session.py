"""One explicit private round on a named published research desk. No cron or sharing.

python -m scripts.forum_session --desk culture [--start]
With no --start this is strictly a status check. A repeat never retries an old round.
"""

import argparse
import os
from types import SimpleNamespace

from app.services.agent_forum import service
from app.services.digest.specialists import DOMAINS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desk", choices=tuple(DOMAINS), required=True)
    parser.add_argument("--start", action="store_true")
    args = parser.parse_args()
    if not service.enabled():
        raise SystemExit("Forum is not enabled for subscription use")
    owner = SimpleNamespace(id=int(os.environ["M3_TRIAL_USER_ID"]))
    with service.SessionLocal() as db:
        service.require_owner(db, owner)
        options = service.candidates_for(owner, db)
        key = next(
            (
                k
                for k, v in options.items()
                if v["category"] == "专题" and v["label"] == DOMAINS[args.desk][0]
            ),
            None,
        )
        if not key:
            raise SystemExit("No current sources")
        print("FORUM", key, options[key]["cutoff"], len(options[key]["refs"]))
        seq = service.command(db, owner, key, "open", 0, "operator") if args.start else None
    if seq:
        service.run(key, seq)
    with service.SessionLocal() as db:
        topic = db.get(service.Topic, key)
        if topic:
            for event in service.ledger(db, topic):
                d = event.data
                print(
                    "FORUM",
                    event.seq,
                    event.kind,
                    d.get("model"),
                    d.get("input"),
                    d.get("output"),
                    len(d.get("body", "")),
                    d.get("http"),
                )
            print("FORUM shared", topic.shared, "active", bool(topic.active))


if __name__ == "__main__":
    main()
