"""Offline preview. python -m scripts.preview_product_updates --cutoff YYYY-MM-DD > newsletter.html"""

import argparse
import json
from datetime import date
from pathlib import Path

from app.services.product_updates import issue_for, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=Path("web/src/components/releaseEditions.json")
    )
    parser.add_argument("--cutoff", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    issue = issue_for(json.loads(args.manifest.read_text(encoding="utf-8")), args.cutoff)
    if not issue["items"]:
        parser.error("No updates in the selected week")
    print(render(issue, args.cutoff)[1])


if __name__ == "__main__":
    main()
