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
from .owners import describe_owner

_ACK_RE = re.compile(r"bytes_acked:(\d+)")
_SENT_RE = re.compile(r"bytes_sent:(\d+)")
_RECV_RE = re.compile(r"bytes_received:(\d+)")
_UID_RE = re.compile(r"\buid:(\d+)")
_INO_RE = re.compile(r"\bino:(\d+)")
_CGROUP_RE = re.compile(r"\bcgroup:(\S+)")
_USER_RE = re.compile(r'users:\(\("([^"]*)",pid=(\d+)')


@dataclass
class SocketStat:
    local_ip: str
    local_port: int
    peer_ip: str
    peer_port: int
    bytes_out: int
    bytes_in: int
    peer_class: str = "unknown"
    uid: int | None = None
    inode: int = 0
    cgroup: str = ""
    proc_name: str = ""
    pid: int = 0

    @property
    def key(self):
        return (self.local_ip, self.local_port, self.peer_ip, self.peer_port)

    @property
    def owner(self) -> dict:
        return describe_owner(self.uid, self.cgroup, self.proc_name, self.pid)


def parse_socket_meta(line: str) -> dict:
    """解析 ss -e/-p 附加在连接行上的 UID、inode、cgroup 与进程。"""
    uid_match = _UID_RE.search(line)
    inode_match = _INO_RE.search(line)
    cgroup_match = _CGROUP_RE.search(line)
    user_match = _USER_RE.search(line)
    cgroup = cgroup_match.group(1) if cgroup_match else ""
    proc_name = user_match.group(1) if user_match else ""
    pid = int(user_match.group(2)) if user_match else 0
    if uid_match:
        uid = int(uid_match.group(1))
    elif inode_match or cgroup or user_match:
        # ss 常省略 uid:0，出现其他属主字段而无 uid 时只能来自 root。
        uid = 0
    else:
        uid = None
    return {
        "uid": uid,
        "inode": int(inode_match.group(1)) if inode_match else 0,
        "cgroup": cgroup,
        "proc_name": proc_name,
        "pid": pid,
    }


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
            meta = parse_socket_meta(line)
            current = SocketStat(
                local_ip=local_ip,
                local_port=local_port,
                peer_ip=peer_ip,
                peer_port=peer_port,
                bytes_out=0,
                bytes_in=0,
                peer_class=(classifier.classify(peer_ip) if classifier else classify_peer(peer_ip)),
                **meta,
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
        ["ss", "-tiniepH", "state", "established"],
        ["ss", "-tinieH", "state", "established"],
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


def _empty_service(owner: dict):
    return {
        "service_key": owner["key"],
        "label": owner["label"],
        "uid": owner["uid"],
        "user": owner["user"],
        "cgroup": owner["cgroup"],
        "process": owner["process"],
        "pids": set(),
        "ports": set(),
        "tx_bytes": 0,
        "rx_bytes": 0,
        "tx_lan_bytes": 0,
        "tx_wan_bytes": 0,
        "rx_lan_bytes": 0,
        "rx_wan_bytes": 0,
        "conns": 0,
        "conns_lan": 0,
        "conns_wan": 0,
        "peers": set(),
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
        """返回端口、网卡分类与服务归属聚合结果。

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
        by_service_iface: dict = {}
        ports: dict = {}
        included = 0
        peer_all = set()
        owner_supported = False
        owner_sockets = 0
        unowned_sockets = 0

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

                owner = sock.owner
                if owner["key"]:
                    owner_supported = True
                    owner_sockets += 1
                    services = by_service_iface.setdefault(iface, {})
                    service = services.get(owner["key"])
                    if service is None:
                        service = _empty_service(owner)
                        service["proc_names"] = set()
                        services[owner["key"]] = service
                    service["tx_bytes"] += d_out
                    service["rx_bytes"] += d_in
                    service["tx_%s_bytes" % cls] += d_out
                    service["rx_%s_bytes" % cls] += d_in
                    service["conns"] += 1
                    if cls in ("lan", "wan"):
                        service["conns_%s" % cls] += 1
                    if sock.local_port:
                        service["ports"].add(int(sock.local_port))
                    if sock.pid:
                        service["pids"].add(int(sock.pid))
                    if sock.proc_name:
                        service["proc_names"].add(sock.proc_name)
                    if sock.peer_ip and not sock.peer_ip.startswith("127."):
                        service["peers"].add(sock.peer_ip)
                        if cls == "lan":
                            service["peers_lan"].add(sock.peer_ip)
                        elif cls == "wan":
                            service["peers_wan"].add(sock.peer_ip)
                else:
                    unowned_sockets += 1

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

        by_service = {}
        for name, services in by_service_iface.items():
            rows = []
            for service in services.values():
                service["tx_bps"] = service["tx_bytes"] / dt
                service["rx_bps"] = service["rx_bytes"] / dt
                service["tx_lan_bps"] = service["tx_lan_bytes"] / dt
                service["tx_wan_bps"] = service["tx_wan_bytes"] / dt
                service["rx_lan_bps"] = service["rx_lan_bytes"] / dt
                service["rx_wan_bps"] = service["rx_wan_bytes"] / dt
                service["pids"] = sorted(service["pids"])
                service["ports"] = sorted(service["ports"])[:12]
                service["peers"] = len(service["peers"])
                service["peers_lan"] = len(service["peers_lan"])
                service["peers_wan"] = len(service["peers_wan"])
                proc_names = sorted(service.pop("proc_names", set()))
                if proc_names:
                    service["process"] = ",".join(proc_names[:3])
                rows.append(service)
            rows.sort(key=lambda item: item["tx_bps"], reverse=True)
            by_service[name] = rows

        return {
            "ports": ports,
            "conns": included,
            "peers": len(peer_all),
            "tracked_sockets": len(seen),
            "by_iface": by_iface,
            "by_service": by_service,
            "owner_supported": owner_supported,
            "owner_sockets": owner_sockets,
            "unowned_sockets": unowned_sockets,
        }
