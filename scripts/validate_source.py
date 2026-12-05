#!/usr/bin/env python3
"""校验仓库是否符合 FnDepot V2 外部源规范。

用法：python3 scripts/validate_source.py [--root <repo>]
退出码 0 = 通过（可能有警告）；1 = 存在错误。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from source_lib import validate_source  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="校验 FnDepot V2 源索引")
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
        help="仓库根目录（默认：项目根）",
    )
    args = parser.parse_args()
    root = Path(args.root).resolve()
    errors, warnings = validate_source(root)

    for message in warnings:
        print("[WARN] %s" % message)
    for message in errors:
        print("[ERROR] %s" % message)
    print("")
    if errors:
        print("校验失败：%d 个错误，%d 个警告（%s）" % (len(errors), len(warnings), root))
        return 1
    print("校验通过：0 个错误，%d 个警告（%s）" % (len(warnings), root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
