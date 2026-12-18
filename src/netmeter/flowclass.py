"""按对端 IP 判断流量属于内网还是公网。

分类只依赖地址本身（RFC1918 / ULA / 链路本地 / 回环 / CGNAT），
不依赖路由表，因此不会因为策略路由或 VPN 产生额外权限要求。

注意：``100.64.0.0/10`` 是运营商级 NAT（CGNAT）地址，虽然不可全球路由，
但它不是用户局域网，按"公网侧"统计更符合"是否出网"的语义。
"""

from __future__ import annotations

from ipaddress import ip_address, ip_network

_CGNAT = ip_network("100.64.0.0/10")

CLASS_LABELS = {
    "lan": "内网",
    "wan": "公网",
    "unknown": "未识别",
}

CLASS_COLORS = {
    "lan": "#34d399",
    "wan": "#38bdf8",
    "unknown": "#647a94",
}


def classify_peer(value, lan_peers=None, lan_networks=None) -> str:
    """返回 ``lan`` / ``wan`` / ``unknown``。

    lan_peers/lan_networks 来自本机邻居表与本地接口网段；用于识别
    “同链路但地址是全局 IPv6”的电视/NAS 互访，不能只按 RFC1918 判断。
    """
    if value is None:
        return "unknown"
    text = str(value).strip()
    if not text or text in ("*", "-", "0.0.0.0", "::"):
        return "unknown"
    text = text.split("%", 1)[0]
    try:
        addr = ip_address(text)
    except ValueError:
        return "unknown"
    if getattr(addr, "ipv4_mapped", None) is not None:
        addr = addr.ipv4_mapped

    if lan_peers and text in lan_peers:
        return "lan"
    if lan_networks:
        for network in lan_networks:
            try:
                if addr in network:
                    return "lan"
            except (TypeError, ValueError):
                continue
    if addr.version == 4 and addr in _CGNAT:
        return "wan"
    if addr.is_loopback:
        return "lan"
    if addr.is_private or addr.is_link_local:
        return "lan"
    if addr.is_global:
        return "wan"
    return "unknown"


def is_private_peer(value, lan_peers=None, lan_networks=None) -> bool:
    return classify_peer(value, lan_peers, lan_networks) == "lan"


class PeerClassifier:
    """把本地邻居/接口网段作为上下文注入到每条 socket 分类。"""

    def __init__(self, peers=None, networks=None) -> None:
        self.peers = set(peers or ())
        self.networks = list(networks or ())

    def classify(self, value) -> str:
        return classify_peer(value, self.peers, self.networks)


def split_known(lan: int, wan: int) -> int:
    """已识别的公网+内网字节数。"""
    return max(0, int(lan or 0)) + max(0, int(wan or 0))
