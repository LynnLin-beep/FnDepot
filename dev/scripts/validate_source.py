#!/usr/bin/env python3
"""FnDepot V2 源发布前校验。

检查 `fnpack.json` 的字段、分类、平台、路径，以及每个 FPK 的 manifest、SHA256
和大小是否与索引一致。CI 与本地发布前都会运行：

    python3 dev/scripts/validate_source.py
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path
from typing import Any, Dict, List

DEV = Path(__file__).resolve().parent.parent
REPO = DEV.parent
INDEX = REPO / "fnpack.json"

CATEGORIES = {
    "影音娱乐",
    "系统工具",
    "编程开发",
    "AI赋能",
    "生活服务",
    "智能智控",
    "教育学习",
    "游戏地带",
    "硬件驱动",
}
PLATFORMS = {"all", "x86", "arm"}
ARCHITECTURES = {"all", "x86", "arm"}
APPNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

errors: List[str] = []
warnings: List[str] = []
checked_packages = 0
checked_previews = 0


def fail(message: str) -> None:
    errors.append(message)


def warn(message: str) -> None:
    warnings.append(message)


def read_manifest(fpk: Path) -> Dict[str, str]:
    with tarfile.open(fpk, "r:gz") as tar:
        raw = tar.extractfile("manifest").read().decode("utf-8")
    manifest = {}
    for line in raw.splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            manifest[key.strip()] = value.strip()
    return manifest


def resolve(relative: str, label: str) -> Path:
    if not isinstance(relative, str) or not relative.strip():
        fail("%s 不是有效路径" % label)
        return REPO / "__invalid__"
    if relative.startswith(("http://", "https://")):
        warn("%s 使用绝对 URL（%s），请确认发布后仍可访问" % (label, relative))
        return REPO / "__remote__"
    path = (REPO / relative.replace("./", "", 1)).resolve()
    if REPO not in path.parents and path != REPO:
        fail("%s 越出仓库目录：%s" % (label, relative))
    return path


def validate_source_info(index: Dict[str, Any]) -> None:
    info = index.get("source_info")
    if not isinstance(info, dict):
        fail("source_info 必须是对象")
        return
    for key in ("name", "author"):
        value = info.get(key)
        if not isinstance(value, str) or not value.strip():
            fail("source_info.%s 必须是非空字符串" % key)
    author = str(info.get("author") or "").strip().lower().replace(" ", "")
    if author == "fndepot":
        fail("source_info.author 不能冒充 FnDepot 官方")
    if "i18n" in info and not isinstance(info["i18n"], dict):
        fail("source_info.i18n 必须是对象")


def validate_app(app_key: str, app: Dict[str, Any]) -> None:
    global checked_packages, checked_previews
    prefix = "apps.%s" % app_key
    if not APPNAME_RE.match(app_key):
        fail("%s 不符合 appname 命名规则（字母/数字开头，仅含字母数字点下划线和短横线）" % prefix)
    if not isinstance(app, dict):
        fail("%s 必须是对象" % prefix)
        return

    for key in ("display_name", "desc"):
        value = app.get(key)
        if not isinstance(value, str) or not value.strip():
            fail("%s.%s 必须是非空字符串" % (prefix, key))

    platform = app.get("platform")
    if isinstance(platform, str):
        platform = [platform]
    if not isinstance(platform, list) or not platform:
        fail("%s.platform 必须是非空数组" % prefix)
        platform = []
    for item in platform:
        if item not in PLATFORMS:
            fail("%s.platform 含非法值：%s" % (prefix, item))

    categories = app.get("categories")
    if not isinstance(categories, list) or not (1 <= len(categories) <= 2):
        fail("%s.categories 必须是 1–2 个分类" % prefix)
        categories = []
    for item in categories:
        if item not in CATEGORIES:
            fail("%s.categories 含非法分类：%s" % (prefix, item))

    if app.get("run_as") not in ("package", "root"):
        fail("%s.run_as 只能是 package 或 root" % prefix)
    if app.get("install_type") not in ("", "root"):
        fail("%s.install_type 只能是空字符串或 root" % prefix)
    if not isinstance(app.get("is_docker"), bool):
        fail("%s.is_docker 必须是布尔值" % prefix)
    if not isinstance(app.get("service_port"), str):
        fail("%s.service_port 必须是字符串" % prefix)

    icon = app.get("icon_url")
    icon_path = resolve(icon, "%s.icon_url" % prefix) if icon else None
    if not icon:
        fail("%s.icon_url 必填" % prefix)
    elif icon_path and icon_path.exists():
        size = icon_path.stat().st_size
        if size > 500 * 1024:
            warn("%s.icon_url 超过 500KB（%.0f KB）" % (prefix, size / 1024))

    readme = app.get("readme_url")
    if readme:
        readme_path = resolve(readme, "%s.readme_url" % prefix)
        if not readme_path.exists():
            fail("%s.readme_url 指向的文件不存在：%s" % (prefix, readme))
        elif readme_path.stat().st_size > 1024 * 1024:
            warn("%s.readme_url 超过 1MB" % prefix)

    previews = app.get("preview_urls") or []
    if not isinstance(previews, list):
        fail("%s.preview_urls 必须是数组" % prefix)
        previews = []
    if len(previews) > 8:
        fail("%s.preview_urls 最多 8 张" % prefix)
    for index, preview in enumerate(previews, 1):
        path = resolve(preview, "%s.preview_urls[%d]" % (prefix, index))
        if not path.exists():
            fail("%s.preview_urls[%d] 指向的文件不存在：%s" % (prefix, index, preview))
        elif path.stat().st_size > 2 * 1024 * 1024:
            warn("%s.preview_urls[%d] 超过 2MB" % (prefix, index))
        checked_previews += 1

    releases = app.get("releases")
    if not isinstance(releases, dict) or not releases:
        fail("%s.releases 必须是非空对象" % prefix)
        return
    if len(releases) > 100:
        fail("%s.releases 超过 100 个版本" % prefix)

    for version, release in releases.items():
        if not VERSION_RE.match(str(version)):
            fail("%s.releases 版本号不规范：%s" % (prefix, version))
        if not isinstance(release, dict):
            fail("%s.releases.%s 必须是对象" % (prefix, version))
            continue
        packages = release.get("packages")
        if not isinstance(packages, dict) or not packages:
            fail("%s.releases.%s.packages 必须是非空对象" % (prefix, version))
            continue
        if not isinstance(release.get("changelog", ""), str):
            fail("%s.releases.%s.changelog 必须是字符串" % (prefix, version))
        for arch, package in packages.items():
            if arch not in ARCHITECTURES:
                fail("%s.releases.%s.packages 含非法架构：%s" % (prefix, version, arch))
                continue
            if not isinstance(package, dict):
                fail("%s.releases.%s.packages.%s 必须是对象" % (prefix, version, arch))
                continue
            download = package.get("download_url")
            path = resolve(download, "%s.releases.%s.packages.%s.download_url" % (prefix, version, arch))
            if not download:
                fail("%s.releases.%s.packages.%s 缺少 download_url" % (prefix, version, arch))
                continue
            if path == REPO / "__remote__":
                continue
            if not path.is_file():
                fail("%s 指向的 FPK 不存在：%s" % (prefix, download))
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            declared = package.get("sha256")
            if not isinstance(declared, str) or not SHA256_RE.match(declared):
                fail("%s.releases.%s.packages.%s.sha256 缺失或格式错误" % (prefix, version, arch))
            elif declared != digest:
                fail("%s 的 sha256 与文件不一致（期望 %s，实际 %s）" % (download, declared, digest))
            size = package.get("size")
            if not isinstance(size, int) or size < 0:
                fail("%s.releases.%s.packages.%s.size 必须是非负整数" % (prefix, version, arch))
            elif size != path.stat().st_size:
                fail("%s 的 size 与文件不一致（期望 %s，实际 %s）" % (download, size, path.stat().st_size))
            try:
                manifest = read_manifest(path)
            except Exception as exc:  # noqa: BLE001
                fail("%s 无法读取 manifest：%s" % (download, exc))
                continue
            if manifest.get("appname") != app_key:
                fail("%s 的 manifest.appname=%s，与索引键 %s 不一致" % (download, manifest.get("appname"), app_key))
            if manifest.get("version") != version:
                fail("%s 的 manifest.version=%s，与索引版本 %s 不一致" % (download, manifest.get("version"), version))
            if manifest.get("platform") not in PLATFORMS:
                fail("%s 的 manifest.platform=%s 非法" % (download, manifest.get("platform")))
            if manifest.get("service_port") and app.get("service_port") and manifest["service_port"] != app["service_port"]:
                fail("%s 的 manifest.service_port 与索引不一致" % download)
            checked_packages += 1


def main() -> int:
    if not INDEX.is_file():
        print("✗ 找不到 fnpack.json：%s" % INDEX)
        return 1
    try:
        index = json.loads(INDEX.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print("✗ fnpack.json 不是严格 JSON：%s" % exc)
        return 1

    if not isinstance(index, dict):
        fail("根节点必须是对象")
    if index.get("schema_version") != "2" or not isinstance(index.get("schema_version"), str):
        fail('schema_version 必须是字符串 "2"')
    validate_source_info(index)
    apps = index.get("apps")
    if not isinstance(apps, dict) or not apps:
        fail("apps 必须是非空对象")
        apps = {}
    if len(apps) > 5000:
        fail("apps 超过 5000 个应用")
    for app_key, app in apps.items():
        validate_app(app_key, app)

    for message in warnings:
        print("⚠ %s" % message)
    for message in errors:
        print("✗ %s" % message)

    if errors:
        print("\n校验失败：%d 个错误，%d 个警告" % (len(errors), len(warnings)))
        return 1

    print(
        "✓ FnDepot V2 源校验通过：%d 个应用、%d 个安装包、%d 张预览图，%d 个警告"
        % (len(apps), checked_packages, checked_previews, len(warnings))
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
