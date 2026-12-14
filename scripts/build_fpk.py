#!/usr/bin/env python3
"""把源码打包成 fnOS 可安装的 .fpk。

优先调用官方 fnpack（tools/fnpack 或 PATH 中的 fnpack）；没有时使用内置的
纯 Python 打包器，产物结构与官方 fnpack 一致（app.tgz + cmd + config + 图标 + manifest + wizard）。

用法：
    python3 scripts/build_fpk.py                 # 生成未签名包（本地调试/自用）
    python3 scripts/build_fpk.py --signed        # 使用已导入的开发者证书签名
    python3 scripts/build_fpk.py --python-only   # 强制使用内置打包器
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "netmeter"
PKG = ROOT / "fnpack"
APP_DIST = ROOT / "netmeter"
DIST = APP_DIST / "fpk"


def read_version() -> str:
    text = (SRC / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not match:
        raise SystemExit("无法从 src/netmeter/__init__.py 读取版本号")
    return match.group(1)


def sync_sources() -> None:
    (PKG / "app" / "server").mkdir(parents=True, exist_ok=True)
    (PKG / "wizard").mkdir(parents=True, exist_ok=True)
    (PKG / "app" / "www").mkdir(parents=True, exist_ok=True)
    target = PKG / "app" / "server" / "netmeter"
    if target.exists():
        shutil.rmtree(target)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
    shutil.copytree(SRC, target, ignore=ignore)
    for name in ("LICENSE", "README.md"):
        candidate = ROOT / name
        if candidate.exists():
            shutil.copy2(candidate, PKG / "app" / "server" / name)
    print("已同步源码 -> %s" % target.relative_to(ROOT))


def ensure_manifest_version(version: str) -> None:
    path = PKG / "manifest"
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^version\s*=.*$", "version               = %s" % version, text)
    path.write_text(text, encoding="utf-8")


def check_inputs() -> None:
    required = [
        PKG / "manifest",
        PKG / "ICON.PNG",
        PKG / "ICON_256.PNG",
        PKG / "config" / "privilege",
        PKG / "config" / "resource",
        PKG / "app" / "ui" / "config",
        PKG / "app" / "ui" / "images" / "icon_64.png",
        PKG / "app" / "ui" / "images" / "icon_256.png",
        PKG / "app" / "server" / "netmeter" / "__main__.py",
        APP_DIST / "README.md",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required if not p.exists()]
    if missing:
        raise SystemExit("缺少必要文件：\n  " + "\n  ".join(missing) + "\n请先运行 scripts/make_icons.py")
    for path in (PKG / "config" / "privilege", PKG / "config" / "resource", PKG / "app" / "ui" / "config"):
        json.loads(path.read_text(encoding="utf-8"))
    for script in (PKG / "cmd").iterdir():
        if script.is_file():
            os.chmod(script, 0o755)


def find_fnpack() -> str | None:
    local = ROOT / "tools" / "fnpack"
    if local.exists() and os.access(local, os.X_OK):
        return str(local)
    return shutil.which("fnpack")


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


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def build_python_only(version: str) -> Path:
    """复刻 fnpack 1.3.3 的包结构。"""
    DIST.mkdir(parents=True, exist_ok=True)
    out = DIST / ("netmeter-%s.fpk" % version)
    app_dir = PKG / "app"

    # 1) app.tgz：app/ 内容 + config/privilege + config/resource
    app_buf = io.BytesIO()
    with tarfile.open(fileobj=app_buf, mode="w:gz", compresslevel=9) as tar:
        for entry in sorted(app_dir.iterdir(), key=lambda p: p.name):
            tar.add(str(entry), arcname=entry.name, recursive=True)
        for name in ("privilege", "resource"):
            data = (PKG / "config" / name).read_bytes()
            _add_bytes(tar, "config/" + name, data)
    app_bytes = app_buf.getvalue()

    # 2) fpk = tar.gz(manifest + icons + cmd + config + wizard + app.tgz)
    with tarfile.open(out, "w:gz", compresslevel=9) as tar:
        _add_bytes(tar, "app.tgz", app_bytes, 0o644)
        dirinfo = tarfile.TarInfo("cmd")
        dirinfo.type = tarfile.DIRTYPE
        dirinfo.mode = 0o755
        tar.addfile(dirinfo)
        for script in sorted((PKG / "cmd").iterdir(), key=lambda p: p.name):
            _add_bytes(tar, "cmd/" + script.name, script.read_bytes(), 0o755)
        dirinfo = tarfile.TarInfo("config")
        dirinfo.type = tarfile.DIRTYPE
        dirinfo.mode = 0o755
        tar.addfile(dirinfo)
        for name in ("privilege", "resource"):
            _add_bytes(tar, "config/" + name, (PKG / "config" / name).read_bytes(), 0o644)
        for name in ("ICON.PNG", "ICON_256.PNG", "manifest"):
            _add_bytes(tar, name, (PKG / name).read_bytes(), 0o644)
        dirinfo = tarfile.TarInfo("wizard")
        dirinfo.type = tarfile.DIRTYPE
        dirinfo.mode = 0o755
        tar.addfile(dirinfo)
        for wizard_file in sorted((PKG / "wizard").glob("*")):
            if wizard_file.is_file():
                _add_bytes(tar, "wizard/" + wizard_file.name, wizard_file.read_bytes())
    return out


def parse_manifest(data: str) -> dict:
    result = {}
    for line in data.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        result[key.strip()] = value.strip()
    return result


def verify_fpk(path: Path, version: str) -> dict:
    report = {}
    with tarfile.open(path, "r:gz") as outer:
        names = set(outer.getnames())
        required = {
            "app.tgz",
            "manifest",
            "ICON.PNG",
            "ICON_256.PNG",
            "config/privilege",
            "config/resource",
            "cmd/main",
            "wizard",
        }
        missing = required - names
        if missing:
            raise SystemExit("fpk 结构校验失败，缺少：%s" % ", ".join(sorted(missing)))

        manifest = parse_manifest(outer.extractfile("manifest").read().decode("utf-8"))
        for key in ("appname", "version", "display_name", "platform", "source", "service_port"):
            if not manifest.get(key):
                raise SystemExit("manifest 缺少字段：%s" % key)
        if manifest["version"] != version:
            raise SystemExit("manifest 版本 %s 与源码版本 %s 不一致" % (manifest["version"], version))
        app_tar_bytes = outer.extractfile("app.tgz").read()

    with tarfile.open(fileobj=io.BytesIO(app_tar_bytes), mode="r:gz") as app_tar:
        app_names = set(app_tar.getnames())
        must = {
            "ui/config",
            "ui/images/icon_64.png",
            "ui/images/icon_256.png",
            "server/netmeter/__main__.py",
            "server/netmeter/web.py",
            "server/netmeter/static/index.html",
            "server/netmeter/static/app.js",
            "server/netmeter/static/style.css",
            "config/privilege",
            "config/resource",
        }
        missing = must - app_names
        if missing:
            raise SystemExit("app.tgz 内容校验失败，缺少：%s" % ", ".join(sorted(missing)))
        if any("__pycache__" in n for n in app_names):
            raise SystemExit("app.tgz 中不应包含 __pycache__")
        # 包内代码必须与 src 完全一致，防止打包到过期副本
        for source_file in sorted(SRC.rglob("*")):
            if not source_file.is_file() or "__pycache__" in source_file.parts:
                continue
            rel = "server/netmeter/" + source_file.relative_to(SRC).as_posix()
            if rel not in app_names:
                raise SystemExit("app.tgz 缺少源码文件：%s" % rel)
            packaged = app_tar.extractfile(rel).read()
            if packaged != source_file.read_bytes():
                raise SystemExit("app.tgz 中的 %s 与源码不一致" % rel)
        ui_config = json.loads(app_tar.extractfile("ui/config").read().decode("utf-8"))
        entry = ui_config[".url"]["netmeter.main"]
        if entry.get("gatewayPrefix"):
            if not entry.get("gatewaySocket"):
                raise SystemExit("统一网关入口缺少 gatewaySocket")
        elif str(entry.get("port")) != str(manifest["service_port"]):
            raise SystemExit("桌面入口端口与 manifest.service_port 不一致")
        with tempfile.TemporaryDirectory() as tmp:
            try:
                app_tar.extractall(tmp, filter="data")
            except TypeError:  # Python < 3.12
                app_tar.extractall(tmp)
            proc = subprocess.run(
                [sys.executable, "-m", "compileall", "-q", os.path.join(tmp, "server")],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            )
            if proc.returncode != 0:
                raise SystemExit(
                    "打包内 Python 代码编译失败：\n%s" % proc.stdout.decode("utf-8", "replace")
                )
        report["app_entries"] = len(app_names)

    report.update(
        {
            "appname": manifest["appname"],
            "version": manifest["version"],
            "display_name": manifest["display_name"],
            "service_port": manifest["service_port"],
            "outer_entries": len(names),
        }
    )
    # 入口配置里再次确认
    assert ui_config  # noqa: S101
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 NetMeter .fpk")
    parser.add_argument("--signed", action="store_true", help="使用已导入的开发者证书签名")
    parser.add_argument("--python-only", action="store_true", help="强制使用内置打包器")
    parser.add_argument("--skip-source-sync", action="store_true")
    parser.add_argument("--output-dir", default=str(DIST))
    parser.add_argument("--no-source", action="store_true", help="不更新 fnpack.json 源索引")
    parser.add_argument("--changelog", default=None, help="写入 fnpack.json 的版本更新说明")
    args = parser.parse_args()

    version = read_version()
    print("NetMeter 版本 %s" % version)
    if not args.skip_source_sync:
        sync_sources()
    ensure_manifest_version(version)
    check_inputs()

    fnpack = None if args.python_only else find_fnpack()
    if fnpack:
        produced = build_with_fnpack(fnpack, args.signed)
        DIST.mkdir(parents=True, exist_ok=True)
        final = Path(args.output_dir) / ("netmeter-%s.fpk" % version)
        if produced.resolve() != final.resolve():
            shutil.copy2(produced, final)
            produced.unlink()
        print("使用官方 fnpack 打包完成%s" % ("" if args.signed else "（未签名，仅供本地安装测试）"))
    else:
        print("未找到 fnpack，使用内置打包器")
        produced = build_python_only(version)
        final = Path(args.output_dir) / produced.name
        if produced.resolve() != final.resolve():
            shutil.copy2(produced, final)
            produced.unlink()

    info = verify_fpk(final, version)
    APP_DIST.mkdir(parents=True, exist_ok=True)
    for icon_name in ("ICON.PNG", "ICON_256.PNG"):
        shutil.copy2(PKG / icon_name, APP_DIST / icon_name)

    digest = hashlib.sha256(final.read_bytes()).hexdigest()
    size = final.stat().st_size
    if not args.no_source:
        try:
            from source_lib import update_source
        except ImportError:
            sys.path.insert(0, str(ROOT / "scripts"))
            from source_lib import update_source
        update_source(ROOT, version, final, args.changelog)
        print("已更新 FnDepot 源索引：%s" % (ROOT / "fnpack.json"))
    print("")
    print("包结构校验通过：%s" % final)
    print("  应用      : %s (%s)" % (info["display_name"], info["appname"]))
    print("  版本/端口 : %s / %s" % (info["version"], info["service_port"]))
    print("  外层条目  : %d，app.tgz 条目：%d" % (info["outer_entries"], info["app_entries"]))
    print("  大小      : %.2f MB" % (size / 1024 / 1024))
    print("  SHA256    : %s" % digest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
