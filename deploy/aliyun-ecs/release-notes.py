"""Summarize only the release actually served. No user data or model requests."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

MANIFEST = "web/src/components/releaseEditions.json"


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def compare(previous, target):
    current = json.loads(git("show", f"{target}:{MANIFEST}"))
    if not previous:
        return "缺少上一服务版本，本次仅核对清单。", True
    if previous == target:
        return "相同版本重新部署，无新增期次。", False
    if git("merge-base", previous, target) != git("rev-parse", previous):
        return "回退或跨分支发布，仅核对目标版本。", False
    history = json.loads(git("show", f"{previous}:{MANIFEST}"))
    if current[-len(history):] != history:
        return "历史期次有改动，请核对旧链接、已读和周报去重。", True
    new = current[:len(current) - len(history)]
    if new:
        count = sum(len(entry["items"]) for entry in new)
        return f"本次发布新增 {len(new)} 期，共 {count} 条。", False
    paths = git("diff", "--no-renames", "--name-only", previous, target, "--",
                "web/src", "app/api", "app/services", "app/templates").splitlines()
    if not paths:
        return "未触及产品页面与服务，无新增摘要。", False
    trailers = git("log", "-1", "--format=%(trailers:key=Release-Note,valueonly)", target)
    if re.search(r"^skip[ \t]+\S", trailers, re.I | re.M):
        return "本批不出刊，原因已随末次提交记录。", False
    return f"涉及 {len(paths)} 个产品文件，未新增期次，请核对是否遗漏用户可见变化。", True


def verify(previous, target):
    expected = Path(MANIFEST).read_bytes()
    with urlopen("http://127.0.0.1:8000/release-editions.json", timeout=5) as response:
        if response.read(len(expected) + 1) != expected:
            return "站点更新清单与本次构建不一致，请核对静态资源。", True
    latest = json.loads(expected)[0]["id"]
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.[1-9][0-9]*", latest):
        return "更新期号无效。", True
    result, warn = compare(previous, target)
    return f"站点清单一致，最新 {latest}。{result}", warn


if __name__ == "__main__":
    try:
        result, warn = verify(*sys.argv[1:])
    except (OSError, ValueError, KeyError, IndexError, subprocess.CalledProcessError) as exc:
        result, warn = f"更新摘要核对未完成（{type(exc).__name__}）。", True
    print(("::warning::" if warn else "[INFO] ") + result)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("### 站内更新摘要\n\n" + result + "\n\n")
