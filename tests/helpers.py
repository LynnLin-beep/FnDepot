"""测试辅助：假的采样器与数据种子。"""

from __future__ import annotations

import time


class StubSampler:
    def __init__(self, store, ifaces=("eth0",), iface="eth0") -> None:
        self.store = store
        self.iface = iface
        self.woken = 0
        self._snapshot = {
            "iface": iface,
            "latest": {
                "ts": int(time.time()),
                "iface": iface,
                "rx_bps": 1250000.0,
                "tx_bps": 250000.0,
                "rx_pps": 900.0,
                "tx_pps": 120.0,
                "rx_lan_bps": 250000.0,
                "rx_wan_bps": 900000.0,
                "tx_lan_bps": 50000.0,
                "tx_wan_bps": 200000.0,
                "class_available": True,
                "rx_total": 100,
                "tx_total": 200,
                "rx_errs": 0,
                "tx_errs": 0,
                "rx_drop": 0,
                "tx_drop": 0,
            },
            "series": [
                {
                    "ts": int(time.time()) - 10 + i,
                    "rx_bps": 1000.0 * i,
                    "tx_bps": 100.0 * i,
                    "rx_lan_bps": 200.0 * i,
                    "rx_wan_bps": 800.0 * i,
                    "tx_lan_bps": 20.0 * i,
                    "tx_wan_bps": 80.0 * i,
                    "class_available": True,
                }
                for i in range(10)
            ],
            "services": [
                {
                    "service_key": "cg:0:/system.slice/demo.service",
                    "label": "demo",
                    "uid": 0,
                    "user": "",
                    "cgroup": "/system.slice/demo.service",
                    "process": "",
                    "pids": [],
                    "ports": [51413],
                    "tx_bytes": 128000,
                    "rx_bytes": 2400,
                    "tx_lan_bytes": 8000,
                    "tx_wan_bytes": 120000,
                    "rx_lan_bytes": 400,
                    "rx_wan_bytes": 2000,
                    "tx_bps": 64000.0,
                    "rx_bps": 1200.0,
                    "tx_lan_bps": 4000.0,
                    "tx_wan_bps": 60000.0,
                    "rx_lan_bps": 200.0,
                    "rx_wan_bps": 1000.0,
                    "conns": 3,
                    "peers": 12,
                    "peers_lan": 2,
                    "peers_wan": 10,
                }
            ],
            "service_owner_supported": True,
            "service_unowned_conns": 0,
            "ports": [
                {
                    "port": 51413,
                    "tx_bps": 64000.0,
                    "rx_bps": 1200.0,
                    "tx_lan_bps": 4000.0,
                    "tx_wan_bps": 60000.0,
                    "rx_lan_bps": 200.0,
                    "rx_wan_bps": 1000.0,
                    "conns": 3,
                    "peers": 12,
                    "peers_lan": 2,
                    "peers_wan": 10,
                }
            ],
            "conns": 120,
            "peers": 40,
            "ss_error": None,
            "error": None,
            "class_available": True,
            "class_conns": {"conns_wan": 90, "peers_wan": 30, "conns_lan": 30, "peers_lan": 10},
            "last_sample_ts": int(time.time()),
            "started_at": int(time.time()) - 3600,
            "interfaces": [
                {"name": "eth0", "ipv4": "192.168.1.10", "ipv6": None, "state": "up", "speed_mbps": 1000},
                {"name": "eth1", "ipv4": "10.0.0.2", "ipv6": None, "state": "up", "speed_mbps": 100},
            ],
            "latest_all": {
                "eth0": {"rx_bps": 1250000.0, "tx_bps": 250000.0},
                "eth1": {"rx_bps": 0.0, "tx_bps": 0.0},
            },
        }

    def selected_iface(self, dev=None):
        return self.iface

    def snapshot(self, iface=None):
        data = dict(self._snapshot)
        data["iface"] = iface or self.iface
        return data

    def risk(self, iface=None, max_age=0):
        return {
            "iface": iface or self.iface,
            "score": 42.0,
            "level": "watch",
            "level_label": "需要关注",
            "level_color": "#fbbf24",
            "probability_band": "较低（约 10%~30%）",
            "confidence": 0.5,
            "confidence_label": "中等（12 小时数据）",
            "summary": "测试摘要",
            "basis": {
                "mode": "wan",
                "label": "公网",
                "note": "已排除内网流量",
                "class_coverage": 1.0,
                "classified_share": 0.95,
            },
            "factors": [
                {
                    "key": "uplink_ratio",
                    "label": "上行流量占比",
                    "value": 0.4,
                    "norm": 0.5,
                    "weight": 0.16,
                    "points": 8.0,
                    "status": "watch",
                    "measured": "40.0%",
                    "threshold": "关注 ≥ 35%",
                    "detail": "测试因子",
                    "advice": "测试建议",
                }
            ],
            "advice": ["测试建议"],
            "metrics": {
                "uplink_ratio": 0.4,
                "classification_used": True,
                "effective_daily_upload_gb": 45.0,
                "effective_month_upload_gb": 600.0,
                "sustained_minutes": 60,
                "sampled_minutes": 600,
                "conns_p95": 120,
                "peers_p95": 40,
                "night_share": 0.2,
                "port_profile_share": 0.3,
                "hours_of_data": 12.0,
            },
            "generated_at": int(time.time()),
            "history": [],
            "events": [],
            "disclaimer": "测试免责声明",
        }

    def wake(self):
        self.woken += 1


def seed_minutes(
    store,
    iface="eth0",
    minutes=180,
    tx_per_min=10 * 1024 * 1024,
    rx_per_min=40 * 1024 * 1024,
    wan_share=0.6,
):
    now = int(time.time())
    end = now - now % 60
    start = end - minutes * 60
    rows = []
    class_rows = []
    for ts in range(start, end, 60):
        rows.append((ts, iface, rx_per_min, tx_per_min, rx_per_min / 60.0, tx_per_min / 60.0, 12))
        tx_wan = int(tx_per_min * wan_share)
        rx_wan = int(rx_per_min * wan_share)
        class_rows.append((ts, iface, rx_per_min - rx_wan, tx_per_min - tx_wan, rx_wan, tx_wan))
    store.bulk_insert_minute(rows)
    store.bulk_insert_class(class_rows)
    return start, end
