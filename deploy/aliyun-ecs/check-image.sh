#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
sha=${1:?expected short revision}
[[ "$sha" == "$(git rev-parse --short HEAD)" ]] || exit 1
git diff --quiet HEAD -- app alembic alembic.ini scripts web || exit 1
{
    git ls-files -z -- app alembic alembic.ini scripts | xargs -0 sha256sum
    sha256sum web/src/components/releaseEditions.json | sed 's#web/src/components/releaseEditions.json#web/dist-image/release-editions.json#'
} |
    docker run --rm -i --pull=never --network none --user app --entrypoint sh "ad-research:$sha" -ec '
        test "$GIT_SHA" = "$1"
        test -s web/dist-image/index.html
        test -x scripts/docker-entrypoint.sh
        sha256sum --quiet -c -
        python - <<EOF
from html.parser import HTMLParser
from pathlib import Path
class Assets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = 0
    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        url = d.get("src") if tag == "script" else d.get("href")
        if url and url.startswith("/assets/"):
            if not (root / url.lstrip("/")).is_file():
                raise SystemExit("Missing frontend asset")
            self.scripts += tag == "script"
root = Path("web/dist-image")
assets = Assets()
assets.feed((root / "index.html").read_text())
if not assets.scripts:
    raise SystemExit("No frontend entry script")
EOF
    ' sh "$sha"
echo "[INFO] 镜像 $sha 的版本、源码及前端入口均通过校验"
