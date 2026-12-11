#!/usr/bin/env python3
"""把日摊打包成 fnOS 可安装的 .fpk。

优先调用官方 fnpack（tools/fnpack 或 PATH 中的 fnpack）。构建完成后把产物
复制到 dailycost/fpk/，并更新 FnDepot V2 源索引（可选，用于三方应用源）。

用法：
    python3 scripts/build_fpk.py                 # 构建未签名包（本地安装用）
    python3 scripts/build_fpk.py --signed        # 使用已导入的开发者证书签名
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEV = Path(__file__).resolve().parent.parent
REPO = DEV.parent
SRC = DEV / "src" / "dailycost"
PKG = DEV / "fnpack"
DIST = REPO / "dailycost"
FPK_DIR = DIST / "fpk"
TOOLS = DEV / "tools" / "fnpack"
INDEX = REPO / "fnpack.json"


def read_version() -> str:
    text = (SRC / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("无法从 src/dailycost/__init__.py 读取版本号")
    return match.group(1)


def sync_sources() -> None:
    # 空目录不会被 git 跟踪，构建时补齐 fnpack 需要的骨架目录。
    (PKG / "wizard").mkdir(parents=True, exist_ok=True)
    (PKG / "app" / "www").mkdir(parents=True, exist_ok=True)
    target = PKG / "app" / "server" / "dailycost"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SRC, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    license_file = REPO / "LICENSE"
    if license_file.exists():
        shutil.copy2(license_file, PKG / "app" / "server" / "LICENSE")
    print("已同步源码 -> %s" % target.relative_to(DEV))


def ensure_manifest_version(version: str) -> None:
    path = PKG / "manifest"
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^version\s*=.*$", "version               = %s" % version, text)
    path.write_text(text, encoding="utf-8")


def check_inputs(version: str) -> None:
    required = [
        PKG / "manifest",
        PKG / "ICON.PNG",
        PKG / "ICON_256.PNG",
        PKG / "config" / "privilege",
        PKG / "config" / "resource",
        PKG / "app" / "ui" / "config",
        PKG / "app" / "ui" / "images" / "icon_64.png",
        PKG / "app" / "ui" / "images" / "icon_256.png",
        PKG / "app" / "server" / "dailycost" / "__main__.py",
        PKG / "app" / "server" / "dailycost" / "static" / "index.html",
        PKG / "app" / "server" / "dailycost" / "static" / "app.js",
        PKG / "app" / "server" / "dailycost" / "static" / "style.css",
        PKG / "wizard",
        DIST / "README.md",
    ]
    missing = [str(p.relative_to(REPO)) for p in required if not p.exists()]
    if missing:
        raise SystemExit("缺少必要文件：\n  " + "\n  ".join(missing) + "\n请先运行 python3 scripts/make_icons.py")
    for path in (PKG / "config" / "privilege", PKG / "config" / "resource", PKG / "app" / "ui" / "config"):
        json.loads(path.read_text(encoding="utf-8"))
    for script in (PKG / "cmd").iterdir():
        if script.is_file():
            os.chmod(script, 0o755)
    manifest = {}
    for line in (PKG / "manifest").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            manifest[key.strip()] = value.strip()
    if manifest.get("version") != version:
        raise SystemExit("manifest 版本号与代码版本不一致：%s vs %s" % (manifest.get("version"), version))
    print("输入检查通过（v%s）" % version)


def find_fnpack() -> str:
    if TOOLS.exists() and os.access(TOOLS, os.X_OK):
        return str(TOOLS)
    found = shutil.which("fnpack")
    if not found:
        raise SystemExit("未找到 fnpack。请把官方 fnpack 放到 tools/fnpack，或加入 PATH。")
    return found


def build_with_fnpack(fnpack: str, signed: bool) -> Path:
    for stale in PKG.glob("*.fpk"):
        stale.unlink()
    cmd = [fnpack, "build"]
    if not signed:
        cmd.append("--nosign")
    print("调用官方 fnpack：%s" % " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(PKG), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = proc.stdout.decode("utf-8", "replace")
    print(output.strip())
    if proc.returncode != 0:
        raise SystemExit("fnpack build 失败（退出码 %s）" % proc.returncode)
    produced = sorted(PKG.glob("*.fpk"), key=lambda p: p.stat().st_mtime)
    if not produced:
        raise SystemExit("fnpack 未生成 .fpk 文件")
    return produced[-1]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def publish(fpk: Path, version: str, changelog: str = "") -> Path:
    FPK_DIR.mkdir(parents=True, exist_ok=True)
    target = FPK_DIR / ("dailycost-%s.fpk" % version)
    shutil.copy2(fpk, target)
    for name in ("ICON.PNG", "ICON_256.PNG"):
        shutil.copy2(PKG / name, DIST / name)
    digest = sha256_of(target)
    size = target.stat().st_size
    print("产物：%s（%.1f KB, sha256 %s）" % (target.relative_to(REPO), size / 1024, digest[:16]))
    update_index(version, target, digest, size, changelog)
    return target


def update_index(version: str, fpk: Path, digest: str, size: int, changelog: str = "") -> None:
    index_path = INDEX
    index = {
        "schema_version": "2",
        "source_info": {
            "name": "NetMeter + 日摊 · 应用源",
            "author": "LynnLin-beep",
            "homepage": "https://github.com/LynnLin-beep/FnDepot",
            "description": "流量哨兵 NetMeter 与日摊生活成本账本的外部应用源（FnDepot V2）。",
        },
        "apps": {},
    }
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except ValueError:
            pass
    source_info = index.setdefault("source_info", {})
    source_info.setdefault("name", "NetMeter + 日摊 · 应用源")
    source_info.setdefault("author", "LynnLin-beep")
    source_info.setdefault("homepage", "https://github.com/LynnLin-beep/FnDepot")
    source_info.setdefault("description", "流量哨兵 NetMeter 与日摊生活成本账本的外部应用源（FnDepot V2）。")
    app = index.setdefault("apps", {}).setdefault("dailycost", {})
    app.update(
        {
            "display_name": "日摊 · 生活成本账本",
            "desc": "记录购买时间、价格与预计使用时长，算出日均生活成本、峰谷电费与已回本进度；支持商品一二级标签与自定义标签。",
            "platform": ["all"],
            "maintainer": "LynnLin-beep",
            "maintainer_url": "https://github.com/LynnLin-beep",
            "distributor": "LynnLin-beep",
            "run_as": "package",
            "install_type": "",
            "is_docker": False,
            "service_port": "8897",
            "categories": ["生活服务"],
            "icon_url": "./dailycost/ICON_256.PNG",
            "readme_url": "./dailycost/README.md",
            "preview_urls": [
                "./dailycost/Preview/%d.png" % number for number in range(1, 6)
            ],
        }
    )
    app.pop("bug_report_url", None)
    releases = app.setdefault("releases", {})
    releases[version] = {
        "changelog": changelog or ("日摊 v%s 发布。" % version),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "os_min_version": "0.9.27",
        "packages": {
            "all": {
                "download_url": "./dailycost/fpk/%s" % fpk.name,
                "sha256": digest,
                "size": size,
            }
        },
    }

    def version_key(text: str):
        match = re.match(r"^(\d+(?:\.\d+){0,3})(?:[-+](.+))?$", text)
        if not match:
            return (0,)
        nums = tuple(int(part) for part in match.group(1).split("."))
        return nums + ((1, match.group(2) or "") if match.group(2) else (0, ""))

    app["releases"] = dict(sorted(releases.items(), key=lambda pair: version_key(pair[0]), reverse=True))
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("已更新应用源索引：fnpack.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="打包日摊 .fpk")
    parser.add_argument("--signed", action="store_true", help="使用已导入的开发者证书签名")
    parser.add_argument("--changelog", default="", help="写入 fnpack.json 的版本更新说明")
    args = parser.parse_args()

    version = read_version()
    sync_sources()
    ensure_manifest_version(version)
    check_inputs(version)
    fnpack = find_fnpack()
    fpk = build_with_fnpack(fnpack, args.signed)
    publish(fpk, version, args.changelog)
    return 0


if __name__ == "__main__":
    sys.exit(main())
