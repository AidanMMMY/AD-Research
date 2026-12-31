"""Retired one-shot writer. Kept so stale automation fails explicitly.

The original implementation at 9142c785 divided each symbol's entire factor
history by its latest factor, including stocks in the shared daily bar table.
Normalization belongs in the presentation calculation, never in storage.
"""

import sys


def main() -> int:
    print(
        "已停用全表复权因子归一化。未连接数据库，未改动数据。"
        "请参阅 docs/product/20261231-factor-origin.md。",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    sys.exit(main())
