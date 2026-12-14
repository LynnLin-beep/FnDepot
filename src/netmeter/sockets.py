"""基于 ``ss -tin`` 的 TCP socket 字节计数采集，用于端口级实时速率与公网/内网拆分。

``ss`` 输出的 tcp_info 中 ``bytes_acked`` / ``bytes_received`` 是单条连接的累计字节数。
按 (本地地址, 本地端口, 对端地址, 对端端口) 为键缓存上一次读数，两次采样做差，
再按本地端口、按对端所属网段聚合，就能同时得到：

* 端口级实时速率；
* 每条网卡的"公网 / 内网"上下行字节数；
* 连接数与对端数按公网/内网拆分。

限制：
  * 只统计当前网络命名空间内 TCP established 连接（UDP 无字节计数）；
  * Docker bridge 等独立 netns 中的进程连接可能看不到，其流量会落到"未识别"；
  * 连接在采样周期内建立又关闭时，其字节只能部分统计；
  * 非 root 运行时拿不到进程归属，因此不显示进程名。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass

from .flowclass import classify_peer

_ACK_RE = re.compile(r"bytes_acked:(\d+)")
_SENT_RE = re.compile(r"bytes_sent:(\d+)")
_RECV_RE = re.compile(r"bytes_received:(\d+)")


@dataclass
class SocketStat:
    local_ip: str
    local_port: int
    peer_ip: str
    peer_port: int
    bytes_out: int
    bytes_in: int
    peer_class: str = "unknown"

    @property
    def key(self):
        return (self.local_ip, self.local_port, self.peer_ip, self.peer_port)


def split_addr(text: str):
    """解析 ``1.2.3.4:80`` / ``[fe80::1%eth0]:443`` / ``*:*``。"""
    text = text.strip()
    if not text:
        return "", 0
    if text.startswith("["):
        host, _, rest = text[1:].partition("]")
        port_text = rest.lstrip(":")
    else:
        host, _, port_text = text.rpartition(":")
        if not host:  # 没有冒号，整体当主机
            host, port_text = text, ""
    host = host.split("%", 1)[0]
    try:
        port = int(port_text)
    except ValueError:
        port = 0
    return host, port


def parse_ss_output(text: str, classifier=None) -> list:
    """解析 ``ss -tin``（无表头或无 ``-H`` 均可）输出。"""
    sockets = []
    current = None  # type: SocketStat | None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line[0] not in (" ", "\t"):
            # 连接行：Recv-Q Send-Q Local Peer [State]
            fields = line.split()
            if len(fields) < 4:
                continue
            if fields[0] in ("Recv-Q", "State") or "Address" in fields[2]:
                current = None
                continue
            local_ip, local_port = split_addr(fields[2])
            peer_ip, peer_port = split_addr(fields[3])
            if local_port <= 0:
                current = None
                continue
            current = SocketStat(
                local_ip=local_ip,
                local_port=local_port,
                peer_ip=peer_ip,
                peer_port=peer_port,
                bytes_out=0,
                bytes_in=0,
                peer_class=(classifier.classify(peer_ip) if classifier else classify_peer(peer_ip)),
            )
            sockets.append(current)
        else:
            if current is None:
                continue
            ack = _ACK_RE.search(line)
            sent = _SENT_RE.search(line)
            recv = _RECV_RE.search(line)
            if ack:
                current.bytes_out = int(ack.group(1))
            elif sent:
                current.bytes_out = int(sent.group(1))
            if recv:
                current.bytes_in = int(recv.group(1))
    return sockets


def ss_available() -> bool:
    return shutil.which("ss") is not None


def collect_sockets(timeout: float = 4.0, classifier=None):
    """执行 ss 并返回 (sockets, error)。error 为 None 表示成功。"""
    if not ss_available():
        return [], "ss 命令不可用（iproute2 未安装）"
    cmds = [
        ["ss", "-tinH", "state", "established"],
        ["ss", "-tin", "state", "established"],
        ["ss", "-tin"],
    ]
    last_error = None
    for cmd in cmds:
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            last_error = str(exc)
            continue
        if proc.returncode != 0:
            last_error = proc.stderr.decode("utf-8", "replace").strip() or (
                "ss 退出码 %s" % proc.returncode
            )
            continue
        text = proc.stdout.decode("utf-8", "replace")
        return parse_ss_output(text, classifier), None
    return [], last_error or "ss 执行失败"


def _empty_iface():
    return {
        "tx_lan_bytes": 0,
        "tx_wan_bytes": 0,
        "tx_unknown_bytes": 0,
        "rx_lan_bytes": 0,
        "rx_wan_bytes": 0,
        "rx_unknown_bytes": 0,
        "conns_lan": 0,
        "conns_wan": 0,
        "conns_unknown": 0,
        "peers_lan": set(),
        "peers_wan": set(),
    }


def _empty_port(port: int):
    return {
        "port": port,
        "tx_bytes": 0,
        "rx_bytes": 0,
        "tx_lan_bytes": 0,
        "tx_wan_bytes": 0,
        "tx_unknown_bytes": 0,
        "rx_lan_bytes": 0,
        "rx_wan_bytes": 0,
        "rx_unknown_bytes": 0,
        "conns": 0,
        "conns_lan": 0,
        "conns_wan": 0,
        "peers": set(),
        "peers_lan": set(),
        "peers_wan": set(),
    }


class PortTracker:
    """把每 socket 的累计字节差聚合成端口级、网卡级、公网/内网级速率。"""

    def __init__(self) -> None:
        self._prev: dict = {}

    def reset(self) -> None:
        self._prev = {}

    def update(self, sockets: list, dt: float, ip_iface: dict | None = None, selected: str | None = None, classifier=None):
        """返回端口与网卡聚合结果。

        ip_iface: {本地 IP: 网卡名}，用于把 socket 归到网卡；
        selected: 只对这块网卡输出端口明细（None 表示不限制）。
        """
        if dt <= 0:
            dt = 1.0
        deltas = []
        seen = set()
        for sock in sockets:
            key = sock.key
            prev = self._prev.get(key)
            if prev is None:
                d_out = d_in = 0
            else:
                d_out = max(0, sock.bytes_out - prev[0])
                d_in = max(0, sock.bytes_in - prev[1])
            self._prev[key] = (sock.bytes_out, sock.bytes_in)
            seen.add(key)
            deltas.append((sock, d_out, d_in))

        for key in list(self._prev.keys()):
            if key not in seen:
                del self._prev[key]

        # 如果按 IP 映射后没有一条连接落在所选网卡上（例如取不到地址），
        # 退化处理：把当前所有连接都归到所选网卡，避免端口页全空。
        mapped = 0
        if ip_iface and selected:
            mapped = sum(1 for sock, _, _ in deltas if ip_iface.get(sock.local_ip) == selected)
        fallback = bool(selected) and mapped == 0 and bool(deltas)

        by_iface: dict = {}
        ports: dict = {}
        included = 0
        peer_all = set()

        for sock, d_out, d_in in deltas:
            iface = (ip_iface or {}).get(sock.local_ip)
            if iface is None:
                if fallback or not selected:
                    iface = selected or "__all__"
                else:
                    iface = None

            cls = sock.peer_class
            if cls not in ("lan", "wan"):
                cls = classifier.classify(sock.peer_ip) if classifier else classify_peer(sock.peer_ip)
            if iface:
                entry = by_iface.setdefault(iface, _empty_iface())
                entry["tx_%s_bytes" % cls] += d_out
                entry["rx_%s_bytes" % cls] += d_in
                entry["conns_%s" % cls] += 1
                if sock.peer_ip and not sock.peer_ip.startswith("127."):
                    if cls == "lan":
                        entry["peers_lan"].add(sock.peer_ip)
                    elif cls == "wan":
                        entry["peers_wan"].add(sock.peer_ip)

            if selected is not None and iface != selected:
                continue
            included += 1
            port_entry = ports.get(sock.local_port)
            if port_entry is None:
                port_entry = _empty_port(sock.local_port)
                ports[sock.local_port] = port_entry
            port_entry["tx_bytes"] += d_out
            port_entry["rx_bytes"] += d_in
            port_entry["tx_%s_bytes" % cls] += d_out
            port_entry["rx_%s_bytes" % cls] += d_in
            port_entry["conns"] += 1
            if cls in ("lan", "wan"):
                port_entry["conns_%s" % cls] += 1
            if sock.peer_ip and not sock.peer_ip.startswith("127."):
                peer_all.add(sock.peer_ip)
                if cls == "lan":
                    port_entry["peers_lan"].add(sock.peer_ip)
                elif cls == "wan":
                    port_entry["peers_wan"].add(sock.peer_ip)

        for entry in ports.values():
            entry["tx_bps"] = entry["tx_bytes"] / dt
            entry["rx_bps"] = entry["rx_bytes"] / dt
            entry["tx_lan_bps"] = entry["tx_lan_bytes"] / dt
            entry["tx_wan_bps"] = entry["tx_wan_bytes"] / dt
            entry["rx_lan_bps"] = entry["rx_lan_bytes"] / dt
            entry["rx_wan_bps"] = entry["rx_wan_bytes"] / dt
            entry["peers"] = len(entry["peers_lan"]) + len(entry["peers_wan"])
            entry["peers_lan"] = len(entry["peers_lan"])
            entry["peers_wan"] = len(entry["peers_wan"])

        for name, entry in by_iface.items():
            for key in ("tx_lan", "tx_wan", "tx_unknown", "rx_lan", "rx_wan", "rx_unknown"):
                entry[key + "_bps"] = entry[key + "_bytes"] / dt
            entry["peers_lan"] = len(entry["peers_lan"])
            entry["peers_wan"] = len(entry["peers_wan"])

        return {
            "ports": ports,
            "conns": included,
            "peers": len(peer_all),
            "tracked_sockets": len(seen),
            "by_iface": by_iface,
        }
