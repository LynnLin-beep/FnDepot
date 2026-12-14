"""内核 /procfs 与网卡信息采集（仅标准库）。"""

from __future__ import annotations

import fcntl
import ipaddress
import os
import socket
import struct
import subprocess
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


def _netmask_prefix(mask: str) -> int:
    try:
        value = int(mask, 16)
    except ValueError:
        return 0
    return bin(value).count("1")


def local_networks() -> list:
    """本机接口直连网段（IPv4 + IPv6），用于识别同链路的全局 IPv6 对端。"""
    networks = []
    try:
        lines = PROC_NET_ROUTE.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 8:
            continue
        dest, mask = parts[1], parts[7]
        prefix = _netmask_prefix(mask)
        if prefix == 0:
            continue
        try:
            dest_int = int(dest, 16)
            addr = socket.inet_ntoa(struct.pack("<I", dest_int))
            networks.append(ipaddress.ip_network("%s/%d" % (addr, prefix), strict=False))
        except (OSError, ValueError):
            continue
    try:
        lines = Path("/proc/net/if_inet6").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) < 6 or len(parts[0]) != 32:
            continue
        try:
            addr = socket.inet_ntop(socket.AF_INET6, bytes.fromhex(parts[0]))
            prefix = int(parts[2], 16)
            network = ipaddress.ip_network("%s/%d" % (addr, prefix), strict=False)
        except (OSError, ValueError):
            continue
        if network.is_loopback:
            continue
        networks.append(network)
    return networks


def lan_peers() -> set:
    """邻居表中的本机直连对端（IPv4 ARP + IPv6 ND）。"""
    peers = set()
    try:
        lines = Path("/proc/net/arp").read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) >= 4:
            try:
                flags = int(parts[2], 16)
            except ValueError:
                flags = 0
            if flags & 0x2 and parts[0] not in ("0.0.0.0",):
                peers.add(parts[0])
    # IPv6 邻居表 /proc 没有稳定文件，使用 iproute2；失败时仍可用本地网段兜底。
    try:
        proc = subprocess.run(
            ["ip", "-6", "neigh", "show"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
            check=False,
        )
        text = proc.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        text = ""
    for line in text.splitlines():
        if "lladdr" not in line or "FAILED" in line:
            continue
        addr = line.split()[0].split("%", 1)[0]
        if addr and addr != "::":
            peers.add(addr)
    return peers


def lan_context():
    return lan_peers(), local_networks()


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
