"""Evaluate one reviewed public excerpt supplied as JSON on stdin. Dry-run by default."""

import argparse
import json
import sys

from app.services.llm import ark_pilot as ark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--send-public",
        action="store_true",
        help="Send one public sample to standard Ark (billable)",
    )
    mode.add_argument("--status", action="store_true", help="Read trial counters in Redis")
    args = parser.parse_args()
    if args.status:
        try:
            client = ark.get_redis_client()
            result = {k: client.hgetall(k) for k in ark.ledger_keys()}
            result["cooldown_seconds"] = max(0, client.ttl(ark.PREFIX + "pause"))
            result["units_per_yuan"] = ark.CENT * 100
        except Exception:
            raise SystemExit("ledger_unavailable") from None
    else:
        try:
            item = json.load(sys.stdin)
            title, body = item["title"], item["body"]
            if not isinstance(title, str) or not isinstance(body, str):
                raise ValueError
            if args.send_public:
                rating = ark.run_once(title, body)
                result = {
                    "state": "review_required",
                    "model": ark.MODEL,
                    "importance": rating.importance,
                    "category": rating.event_category,
                    "symbols": len(rating.symbols),
                }
            else:
                payload = ark.prepare(title, body)
                result = {
                    "state": "dry_run",
                    "model": ark.MODEL,
                    "input_bytes": sum(len(m["content"].encode()) for m in payload["messages"]),
                    "max_output_tokens": ark.MAX_OUTPUT,
                    "reserve_cny": ark.RESERVE / (100 * ark.CENT),
                }
        except ark.PilotBlocked as exc:
            raise SystemExit(str(exc)) from None
        except (ValueError, TypeError, KeyError):
            raise SystemExit("invalid_input") from None
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
