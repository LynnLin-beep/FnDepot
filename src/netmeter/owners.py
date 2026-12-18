"""把 ss 提供的 socket 属主信息整理成稳定的服务身份。

普通权限（fnOS 应用商店要求包用户运行）拿不到其他进程的 PID/进程名，
但 `ss -tinie` 仍会暴露每个 TCP socket 的 UID、inode 与 cgroup：

* cgroup 可以定位 systemd 服务（如 ``ssh.service``）或 Docker 容器；
* UID 可以定位应用账号（``/etc/passwd`` 中的用户名）；
* 同 UID 的进程若被系统放在同一个 cgroup 下，合并为一个服务条目；
* 只有确实拿不到任何归属信息时才标记为未归属，绝不按端口猜软件名。
"""

from __future__ import annotations

import pwd
from functools import lru_cache


@lru_cache(maxsize=128)
def user_name(uid: int | None) -> str:
    if uid is None:
        return ""
    try:
        return pwd.getpwuid(int(uid)).pw_name
    except (KeyError, TypeError, ValueError):
        return ""


def _service_from_cgroup(cgroup: str) -> str:
    text = str(cgroup or "").strip().strip("/")
    if not text:
        return ""
    name = text.rsplit("/", 1)[-1]
    if name.startswith("docker-") and name.endswith(".scope"):
        short = name[len("docker-") : -len(".scope")][:12]
        return "Docker 容器 %s" % short if short else "Docker 容器"
    if name.startswith("libpod-") and name.endswith(".scope"):
        short = name[len("libpod-") : -len(".scope")][:12]
        return "容器 %s" % short if short else "容器"
    if name.endswith(".service"):
        name = name[: -len(".service")]
    elif name.endswith(".scope"):
        name = name[: -len(".scope")]
    lowered = name.lower()
    if not name or lowered == "init":
        return ""
    if lowered.startswith("session-") or lowered.startswith("user-"):
        return ""
    return name


def owner_key(uid, cgroup: str = "", proc_name: str = "", pid: int = 0) -> str:
    """同 cgroup + 同 UID 视为同一服务；无 cgroup 时才退回 PID/UID。"""
    group = str(cgroup or "").strip()
    if group and group != "/":
        return "cg:%s:%s" % ("-" if uid is None else uid, group)
    if pid:
        return "pid:%s:%s" % (int(pid), proc_name or "?")
    if uid is not None:
        return "uid:%s" % int(uid)
    return ""


def describe_owner(uid, cgroup: str = "", proc_name: str = "", pid: int = 0) -> dict:
    """返回可直接落库/展示的归属描述；字段全部来自内核或 ss 输出。"""
    username = user_name(uid)
    service = _service_from_cgroup(cgroup)
    if service:
        label = service
        if username and username != "root" and username != service:
            label = "%s · %s" % (service, username)
    elif username:
        label = username
    elif proc_name:
        label = proc_name
    else:
        label = "未归属"

    return {
        "key": owner_key(uid, cgroup, proc_name, pid),
        "label": label,
        "service": service,
        "uid": None if uid is None else int(uid),
        "user": username,
        "cgroup": str(cgroup or ""),
        "process": str(proc_name or ""),
        "pid": int(pid or 0),
    }
