"""FnDepot V2 外部源索引的生成与校验。

参考：https://github.com/EWEDLCM/FnDepot
- 根目录 fnpack.json 是 GitHub 源的强制入口；
- 应用键名必须与 FPK manifest 的 appname 一致；
- 相对 URL 相对 fnpack.json 所在目录解析；
- 每个安装包建议带准确的 sha256 / size；
- categories 只能使用固定分类。
"""

from __future__ import annotations

import hashlib
import json
import re
import tarfile
from datetime import datetime
from pathlib import Path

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
RUN_AS = {"package", "root"}
INSTALL_TYPES = {"", "root"}
APP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
SEMVER_RE = re.compile(r"^\d+(\.\d+){0,3}([-+][0-9A-Za-z.-]+)?$")


def read_manifest(path: Path) -> dict:
    data = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip()
    return data


def read_privilege(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def fpk_digest(path: Path) -> dict:
    data = path.read_bytes()
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }


def read_fpk_manifest(path: Path) -> dict:
    with tarfile.open(path, "r:gz") as tar:
        member = tar.extractfile("manifest")
        if member is None:
            raise ValueError("FPK 中缺少 manifest")
        return read_manifest_text(member.read().decode("utf-8"))


def read_manifest_text(text: str) -> dict:
    data = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        data[key.strip()] = value.strip()
    return data


def app_metadata(root: Path) -> dict:
    manifest = read_manifest(root / "fnpack" / "manifest")
    privilege = read_privilege(root / "fnpack" / "config" / "privilege")
    defaults = privilege.get("defaults") or {}
    run_as = str(defaults.get("run-as") or "package")
    port = manifest.get("service_port") or ""
    if "${wizard_port}" in port:
        port = "18473"
    return {
        "display_name": manifest.get("display_name") or manifest.get("appname") or "应用",
        "desc": manifest.get("desc") or "",
        "platform": [manifest.get("platform") or "all"],
        "categories": ["系统工具"],
        "icon_url": "./%s/ICON_256.PNG" % manifest.get("appname", "app"),
        "readme_url": "./%s/README.md" % manifest.get("appname", "app"),
        "maintainer": manifest.get("maintainer") or "LynnLin-beep",
        "distributor": manifest.get("distributor") or manifest.get("maintainer") or "LynnLin-beep",
        "run_as": run_as if run_as in RUN_AS else "package",
        "install_type": manifest.get("install_type") or "",
        "is_docker": False,
        "service_port": port,
        "os_min_version": manifest.get("os_min_version") or "",
    }


def _version_key(version: str):
    match = re.match(r"^(\d+(?:\.\d+){0,3})(?:[-+](.+))?$", version)
    if not match:
        return (0,)
    nums = tuple(int(x) for x in match.group(1).split("."))
    return nums + (1 if match.group(2) else 0, match.group(2) or "")


def _scaffold(source_name: str = "流量哨兵 · NetMeter 应用源") -> dict:
    return {
        "schema_version": "2",
        "source_info": {
            "name": source_name,
            "author": "LynnLin-beep",
            "description": "NetMeter 流量哨兵的外部应用源（FnDepot V2）。",
        },
        "apps": {},
    }


def update_source(
    root: Path,
    version: str,
    fpk_path: Path,
    changelog: str | None = None,
    app_name: str | None = None,
) -> dict:
    """把构建产物写入 FnDepot 源索引（保留已有元数据与历史版本）。"""
    root = Path(root).resolve()
    fpk_path = Path(fpk_path)
    manifest = read_manifest(root / "fnpack" / "manifest")
    app_name = app_name or manifest.get("appname") or "netmeter"
    meta = app_metadata(root)
    digest = fpk_digest(fpk_path)

    source_path = root / "fnpack.json"
    if source_path.exists():
        try:
            source = json.loads(source_path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError("现有 fnpack.json 不是合法 JSON：%s" % exc)
        if source.get("schema_version") != "2":
            raise ValueError("现有 fnpack.json 不是 FnDepot V2 源")
    else:
        source = _scaffold()
    source.setdefault("source_info", {})
    source["source_info"].setdefault("name", "流量哨兵 · NetMeter 应用源")
    source["source_info"].setdefault("author", "LynnLin-beep")
    source.setdefault("apps", {})

    app = source["apps"].setdefault(app_name, {})
    for key in ("display_name", "desc", "platform", "maintainer", "distributor", "run_as", "install_type", "is_docker", "service_port"):
        app[key] = meta[key]
    app.setdefault("categories", meta["categories"])
    app["icon_url"] = meta["icon_url"]
    app["readme_url"] = meta["readme_url"]
    if "preview_urls" in app and not isinstance(app["preview_urls"], list):
        del app["preview_urls"]
    app.setdefault("releases", {})

    try:
        rel = Path(fpk_path).resolve().relative_to(root)
        download_url = "./" + rel.as_posix()
    except ValueError:
        download_url = "./%s/fpk/%s" % (app_name, fpk_path.name)
    release = app["releases"].get(version) or {}
    release["changelog"] = changelog or release.get("changelog") or ("更新至 %s。" % version)
    release["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    if meta["os_min_version"]:
        release["os_min_version"] = meta["os_min_version"]
    release["packages"] = {
        "all": {
            "download_url": download_url,
            "sha256": digest["sha256"],
            "size": digest["size"],
        }
    }
    app["releases"][version] = release
    app["releases"] = {
        key: app["releases"][key]
        for key in sorted(app["releases"], key=_version_key, reverse=True)
    }
    source_path.write_text(
        json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return source


def _resolve_local(root: Path, url: str) -> Path | None:
    if not url or "://" in url:
        return None
    text = url[2:] if url.startswith("./") else url.lstrip("/")
    path = (root / text).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        return None
    return path


def validate_source(root: Path) -> tuple[list, list]:
    """按照 FnDepot V2 规范检查源索引与安装包，返回 (errors, warnings)。"""
    root = Path(root).resolve()
    errors: list = []
    warnings: list = []
    source_path = root / "fnpack.json"
    if not source_path.is_file():
        return ["根目录缺少 fnpack.json"], []
    try:
        source = json.loads(source_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return ["fnpack.json 不是严格 JSON：%s" % exc], []
    if not isinstance(source, dict):
        return ["fnpack.json 顶层必须是对象"], []
    if str(source.get("schema_version")) != "2":
        errors.append('schema_version 必须为字符串 "2"')
    info = source.get("source_info")
    if not isinstance(info, dict):
        errors.append("缺少 source_info 对象")
    else:
        if not str(info.get("name") or "").strip():
            errors.append("source_info.name 不能为空")
        author = str(info.get("author") or "").strip()
        if not author:
            errors.append("source_info.author 不能为空")
        elif author.lower().replace(" ", "") == "fndepot":
            errors.append("source_info.author 不得冒充 FnDepot")
    apps = source.get("apps")
    if not isinstance(apps, dict) or not apps:
        errors.append("apps 必须是非空对象")
        return errors, warnings

    for app_name, app in apps.items():
        prefix = "apps.%s" % app_name
        if not APP_NAME_RE.match(app_name):
            errors.append("%s：应用名只允许字母、数字、点、下划线和短横线" % prefix)
        if not isinstance(app, dict):
            errors.append("%s：必须是对象" % prefix)
            continue
        for field in ("display_name", "desc"):
            if not str(app.get(field) or "").strip():
                errors.append("%s：缺少 %s" % (prefix, field))
        categories = app.get("categories")
        if not isinstance(categories, list) or not categories:
            errors.append("%s：categories 至少一个" % prefix)
        else:
            if len(categories) > 2:
                errors.append("%s：categories 最多两个" % prefix)
            for category in categories:
                if category not in CATEGORIES:
                    errors.append("%s：非法分类 %s" % (prefix, category))
        platform = app.get("platform")
        platforms = [platform] if isinstance(platform, str) else platform
        if not isinstance(platforms, list) or not platforms:
            errors.append("%s：platform 必须是非空数组" % prefix)
            platforms = []
        for value in platforms:
            if value not in PLATFORMS:
                errors.append("%s：非法 platform %s" % (prefix, value))
        if str(app.get("run_as")) not in RUN_AS:
            errors.append("%s：run_as 只允许 package/root" % prefix)
        if str(app.get("install_type")) not in INSTALL_TYPES:
            errors.append('%s：install_type 只允许 "" 或 root' % prefix)
        if not isinstance(app.get("is_docker"), bool):
            errors.append("%s：is_docker 必须是布尔值" % prefix)

        icon = app.get("icon_url")
        if not str(icon or "").strip():
            errors.append("%s：缺少 icon_url" % prefix)
        else:
            icon_path = _resolve_local(root, str(icon))
            if icon_path is None:
                warnings.append("%s：icon_url 不是本地相对路径，无法离线校验" % prefix)
            elif not icon_path.is_file():
                errors.append("%s：图标不存在 %s" % (prefix, icon))
            elif icon_path.stat().st_size > 500 * 1024:
                warnings.append("%s：图标超过 500KB" % prefix)

        readme = app.get("readme_url")
        if readme:
            readme_path = _resolve_local(root, str(readme))
            if readme_path is not None:
                if not readme_path.is_file():
                    errors.append("%s：README 不存在 %s" % (prefix, readme))
                elif readme_path.stat().st_size > 1024 * 1024:
                    warnings.append("%s：README 超过 1MB" % prefix)

        previews = app.get("preview_urls") or []
        if previews:
            if len(previews) > 8:
                errors.append("%s：preview_urls 最多 8 张" % prefix)
            for preview in previews[:8]:
                path = _resolve_local(root, str(preview))
                if path is not None and not path.is_file():
                    errors.append("%s：预览图不存在 %s" % (prefix, preview))

        releases = app.get("releases")
        if not isinstance(releases, dict) or not releases:
            errors.append("%s：缺少 releases" % prefix)
            continue
        if len(releases) > 100:
            errors.append("%s：版本数超过 100" % prefix)
        for version, release in releases.items():
            vprefix = "%s.releases.%s" % (prefix, version)
            if not SEMVER_RE.match(str(version)):
                warnings.append("%s：版本号不是 SemVer 形式" % vprefix)
            if not isinstance(release, dict):
                errors.append("%s：必须是对象" % vprefix)
                continue
            packages = release.get("packages")
            if not isinstance(packages, dict) or not packages:
                errors.append("%s：缺少 packages" % vprefix)
                continue
            for arch, package in packages.items():
                pprefix = "%s.packages.%s" % (vprefix, arch)
                if arch not in PLATFORMS:
                    errors.append("%s：非法架构 %s" % (pprefix, arch))
                if not isinstance(package, dict):
                    errors.append("%s：必须是对象" % pprefix)
                    continue
                url = package.get("download_url")
                if not str(url or "").strip():
                    errors.append("%s：缺少 download_url" % pprefix)
                    continue
                local = _resolve_local(root, str(url))
                if local is None:
                    warnings.append("%s：远程 URL 无法离线校验" % pprefix)
                    continue
                if not local.is_file():
                    errors.append("%s：安装包不存在 %s" % (pprefix, url))
                    continue
                digest = fpk_digest(local)
                size = package.get("size")
                sha = package.get("sha256")
                if not isinstance(size, int) or size <= 0:
                    errors.append("%s：size 必须是正整数" % pprefix)
                elif size != digest["size"]:
                    errors.append(
                        "%s：size 不匹配（JSON %s，实际 %s）"
                        % (pprefix, size, digest["size"])
                    )
                if not isinstance(sha, str) or not SHA_RE.match(sha.lower()):
                    errors.append("%s：sha256 必须是 64 位十六进制" % pprefix)
                elif sha.lower() != digest["sha256"]:
                    errors.append("%s：sha256 不匹配" % pprefix)
                try:
                    manifest = read_fpk_manifest(local)
                except (OSError, tarfile.TarError, ValueError) as exc:
                    errors.append("%s：无法读取 FPK manifest（%s）" % (pprefix, exc))
                    continue
                if manifest.get("appname") != app_name:
                    errors.append(
                        "%s：appname 不一致（FPK %s）" % (pprefix, manifest.get("appname"))
                    )
                if manifest.get("version") != str(version):
                    errors.append(
                        "%s：版本不一致（FPK %s）" % (pprefix, manifest.get("version"))
                    )
                fpk_platform = manifest.get("platform") or "x86"
                if arch != "all" and fpk_platform not in (arch, "all"):
                    errors.append(
                        "%s：FPK platform=%s 与包架构 %s 不一致"
                        % (pprefix, fpk_platform, arch)
                    )
                if arch == "all" and fpk_platform not in ("all", "x86", "arm"):
                    errors.append("%s：FPK platform 非法" % pprefix)
    return errors, warnings
