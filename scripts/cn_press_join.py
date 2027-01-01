"""Validate authorized local Hangzhou Daily HTML snapshots. Metadata output only.

Run python -m scripts.cn_press_join PATH_TO_ONE_ISSUE --title TITLE --issue YYYY-MM-DD
No network, database, generated article links or raw article output.
"""

import argparse
import json
from datetime import date
from pathlib import Path

from app.services.news.print_continuation import MAX_BYTES, Hold, join_issue


def review(issue, title, first, read):
    try:
        return join_issue(issue, title, first, read).metadata()
    except Hold as exc:
        return {"status": "isolated", "reason": str(exc)}
    except (KeyError, OSError):
        return {"status": "isolated", "reason": "unavailable"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--title", required=True)
    parser.add_argument("--issue", type=date.fromisoformat, required=True)
    parser.add_argument("--first", type=int, default=1)
    args = parser.parse_args()

    def read(url):
        path = args.directory / url.rsplit("/", 1)[1]
        if path.is_symlink() or not path.is_file():
            raise Hold("unavailable")
        with path.open("rb") as stream:
            return stream.read(MAX_BYTES + 1)

    print(json.dumps(review(args.issue, args.title, args.first, read), ensure_ascii=False))


if __name__ == "__main__":
    main()
