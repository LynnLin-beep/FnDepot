"""内核 /procfs 与网卡信息采集（仅标准库）。"""

from __future__ import annotations

import fcntl
import os
import socket
import struct
from pathlib import Path

PROC_NET_DEV = Path("/proc/net/dev")
PROC_NET_ROUTE = Path("/proc/net/route")
SYS_NET = Path("/sys/class/net")

SIOCGIFADDR = 0x8915


def parse_net_dev(text: str) -> dict:
    """解析 /proc/net/dev 文本，返回 {iface: counters}。"""
    result: dict = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        name = name.strip().strip("|").strip()
        if not name or name == "face":
            continue
        fields = rest.split()
        if len(fields) < 16:
            continue
        try:
            nums = [int(x) for x in fields[:16]]
        except ValueError:
            continue
        result[name] = {
            "rx_bytes": nums[0],
            "rx_packets": nums[1],
            "rx_errs": nums[2],
            "rx_drop": nums[3],
            "tx_bytes": nums[8],
            "tx_packets": nums[9],
            "tx_errs": nums[10],
            "tx_drop": nums[11],
        }
    return result


def read_net_dev(path: Path = PROC_NET_DEV) -> dict:
    try:
        return parse_net_dev(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return {}


def parse_route(text: str):
    """解析 /proc/net/route，返回默认路由网卡名（无则 None）。"""
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 4:
            continue
        iface, dest, _gw, flags = parts[0], parts[1], parts[2], parts[3]
        try:
            flag = int(flags, 16)
        except ValueError:
            continue
        if dest == "00000000" and flag & 0x0001:
            return iface
    return None


def default_route_iface() -> str | None:
    try:
        return parse_route(PROC_NET_ROUTE.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return None


def iface_ipv4(name: str) -> str | None:
    """通过 ioctl 读取网卡 IPv4 地址，失败返回 None。"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        packed = struct.pack("256s", name.encode("utf-8")[:15])
        res = fcntl.ioctl(sock.fileno(), SIOCGIFADDR, packed)
        return socket.inet_ntoa(res[20:24])
    except OSError:
        return None
    finally:
        sock.close()


def iface_ipv6(name: str) -> str | None:
    path = Path("/proc/net/if_inet6")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    best = None
    for line in lines:
        parts = line.split()
        if len(parts) < 6 or parts[5] != name:
            continue
        raw = parts[0]
        if len(raw) != 32:
            continue
        try:
            addr = socket.inet_ntop(
                socket.AF_INET6, bytes.fromhex(raw)
            )
        except (ValueError, OSError):
            continue
        if addr.startswith("fe80"):
            best = best or addr
        else:
            return addr
    return best


def iface_state(name: str) -> str:
    try:
        return (SYS_NET / name / "operstate").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


def iface_speed_mbps(name: str):
    try:
        value = (SYS_NET / name / "speed").read_text(encoding="utf-8").strip()
        speed = float(value)
        if speed > 0:
            return speed
    except (OSError, ValueError):
        pass
    return None


def list_ifaces(prefixes=None) -> list:
    names = []
    try:
        names = sorted(os.listdir(str(SYS_NET)))
    except OSError:
        names = sorted(read_net_dev().keys())
    out = []
    for name in names:
        if name == "lo":
            continue
        ipv4 = iface_ipv4(name)
        ipv6 = iface_ipv6(name)
        if ipv4 is None and ipv6 is None and not (SYS_NET / name).exists():
            continue
        out.append(
            {
                "name": name,
                "ipv4": ipv4,
                "ipv6": ipv6,
                "state": iface_state(name),
                "speed_mbps": iface_speed_mbps(name),
                "virtual": is_virtual(name, prefixes or []),
            }
        )
    return out


def is_virtual(name: str, prefixes: list) -> bool:
    lowered = name.lower()
    for prefix in prefixes or []:
        if lowered.startswith(str(prefix).lower()):
            return True
    return False


def human_bytes(num) -> str:
    try:
        value = float(num)
    except (TypeError, ValueError):
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    idx = 0
    while abs(value) >= 1024.0 and idx < len(units) - 1:
        value /= 1024.0
        idx += 1
    if idx == 0:
        return "%d %s" % (int(value), units[idx])
    return "%.2f %s" % (value, units[idx])
