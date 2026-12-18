"""采样线程：把 /proc/net/dev 与 ss 的读数变成速率、分钟聚合、端口排行与风险评分。"""

from __future__ import annotations

import collections
import threading
import time
import traceback

from . import procfs
from .risk import RiskEngine
from .sockets import PortTracker, collect_sockets, ss_available
from .flowclass import PeerClassifier

ALL_IFACE = "all"


class Sampler(threading.Thread):
    def __init__(self, cfg, store, logger=None) -> None:
        super().__init__(name="netmeter-sampler", daemon=True)
        self.cfg = cfg
        self.store = store
        self.logger = logger
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.RLock()
        self._prev = {}
        self._ifaces = []
        self._latest = {}
        self._series = {}
        self._ports = []
        self._conns = 0
        self._peers = 0
        self._ss_error = None
        self._error = None
        self._started_at = time.time()
        self._last_sample_ts = 0
        self._last_port_ts = 0.0
        self._last_conn_minute = 0
        self._last_housekeeping = 0.0
        self._last_meta = 0.0
        self._risk_cache = {}
        self._alert_state = {}
        self._last_risk_hour = 0
        self._ip_iface = {}
        self._class_rates = {}
        self._class_ts = 0
        self._class_conns = {}
        self._port_tracker = PortTracker()
        self._services_by_iface = {}
        self._service_owner_supported = False
        self._service_unowned_conns = 0
        self._peer_classifier = PeerClassifier()
        self._last_lan_ctx = 0.0
        self._risk_engine = RiskEngine(cfg.section("risk"))
        self._interval_warned = False

    # ---------------------------------------------------------------- public
    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def wake(self) -> None:
        self._wake_event.set()

    def selected_iface(self, dev=None) -> str:
        configured = str(self.cfg.get("iface") or "auto")
        dev = dev if dev is not None else procfs.read_net_dev()
        names = [n for n in dev.keys() if n != "lo"]
        if configured not in ("auto", "", None) and configured in dev:
            return configured
        route = procfs.default_route_iface()
        if route and route in dev:
            return route
        for name in names:
            if not procfs.is_virtual(name, self.cfg.get("exclude_iface_prefixes") or []):
                return name
        return names[0] if names else ""

    def _aggregate_latest(self):
        items = list(self._latest.values())
        if not items:
            return None
        keys = ("rx_bps", "tx_bps", "rx_pps", "tx_pps", "rx_lan_bps", "rx_wan_bps", "tx_lan_bps", "tx_wan_bps")
        out = {k: sum(float(item.get(k) or 0) for item in items) for k in keys}
        out.update({
            "ts": max(int(item.get("ts") or 0) for item in items),
            "iface": ALL_IFACE,
            "class_available": any(bool(item.get("class_available")) for item in items),
        })
        return out

    def _aggregate_series(self):
        merged = {}
        for series in self._series.values():
            for point in series:
                ts = int(point.get("ts") or 0)
                target = merged.setdefault(ts, {
                    "ts": ts, "rx_bps": 0.0, "tx_bps": 0.0,
                    "rx_lan_bps": 0.0, "rx_wan_bps": 0.0,
                    "tx_lan_bps": 0.0, "tx_wan_bps": 0.0,
                    "class_available": False,
                })
                for key in ("rx_bps", "tx_bps", "rx_lan_bps", "rx_wan_bps", "tx_lan_bps", "tx_wan_bps"):
                    target[key] += float(point.get(key) or 0)
                target["class_available"] = target["class_available"] or bool(point.get("class_available"))
        return [merged[k] for k in sorted(merged)]

    def _aggregate_services(self):
        merged = {}
        for rows in self._services_by_iface.values():
            for row in rows:
                key = row.get("service_key")
                if not key:
                    continue
                target = merged.get(key)
                numeric = (
                    "tx_bytes", "rx_bytes", "tx_lan_bytes", "tx_wan_bytes",
                    "rx_lan_bytes", "rx_wan_bytes", "tx_bps", "rx_bps",
                    "tx_lan_bps", "tx_wan_bps", "rx_lan_bps", "rx_wan_bps", "conns",
                )
                if target is None:
                    skip = set(numeric) | {"ports", "pids", "peers", "peers_lan", "peers_wan"}
                    target = {k: v for k, v in row.items() if k not in skip}
                    target["ports"] = set()
                    target["pids"] = set()
                    target["peers"] = 0
                    target["peers_lan"] = 0
                    target["peers_wan"] = 0
                    merged[key] = target
                for field in numeric:
                    target[field] = float(target.get(field) or 0) + float(row.get(field) or 0)
                target["ports"].update(row.get("ports") or [])
                target["pids"].update(row.get("pids") or [])
                for field in ("peers", "peers_lan", "peers_wan"):
                    target[field] = max(int(target.get(field) or 0), int(row.get(field) or 0))
        out = []
        for row in merged.values():
            row["ports"] = sorted(row["ports"])[:12]
            row["pids"] = sorted(row["pids"])
            out.append(row)
        out.sort(key=lambda item: float(item.get("tx_bps") or 0), reverse=True)
        return out

    def snapshot(self, iface: str | None = None) -> dict:
        with self._lock:
            iface = iface or self.selected_iface()
            if str(iface) == ALL_IFACE:
                latest = self._aggregate_latest()
                series = self._aggregate_series()[-240:]
                ports = []
                services = self._aggregate_services()
            else:
                series = list(self._series.get(iface, []))[-240:]
                latest = self._latest.get(iface)
                ports = [dict(p) for p in self._ports]
                services = [dict(s) for s in self._services_by_iface.get(iface, [])]
            return {
                "iface": iface,
                "latest": dict(latest) if latest else None,
                "series": series,
                "ports": ports,
                "services": services,
                "service_owner_supported": self._service_owner_supported,
                "service_unowned_conns": self._service_unowned_conns,
                "conns": self._conns,
                "peers": self._peers,
                "ss_error": self._ss_error,
                "error": self._error,
                "class_available": bool(self._class_ts),
                "class_conns": dict(self._class_conns),
                "last_sample_ts": self._last_sample_ts,
                "started_at": int(self._started_at),
                "interfaces": [dict(x) for x in self._ifaces],
                "latest_all": {k: dict(v) for k, v in self._latest.items()},
            }

    def risk(self, iface: str | None = None, max_age: float = 20.0) -> dict:
        iface = iface or self.selected_iface()
        with self._lock:
            cached = self._risk_cache.get(iface)
            if cached and time.time() - cached["_ts"] < max_age:
                data = dict(cached)
                data.pop("_ts", None)
                return data
        return self._compute_risk(iface, store_result=False)

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        self._log("sampler started, interval=%ss" % self.cfg.get("sample_interval"))
        while not self._stop_event.is_set():
            started = time.monotonic()
            try:
                self._tick()
            except Exception:  # noqa: BLE001 - 采样线程不能因单次异常退出
                self._error = traceback.format_exc(limit=3)
                self._log("sampling error: %s" % self._error)
            try:
                interval = float(self.cfg.get("sample_interval", 5) or 5)
            except (TypeError, ValueError):
                interval = 5.0
            interval = max(1.0, min(300.0, interval))
            elapsed = time.monotonic() - started
            timeout = max(0.2, interval - elapsed)
            self._wake_event.wait(timeout)
            self._wake_event.clear()
        self._log("sampler stopped")

    # ------------------------------------------------------------------ tick
    def _tick(self) -> None:
        now = time.time()
        ts = int(now)
        dev = procfs.read_net_dev()
        if not dev:
            self._error = "/proc/net/dev 不可读"
            return
        self._error = None
        prefixes = self.cfg.get("exclude_iface_prefixes") or []
        tracked = [n for n in dev.keys() if n != "lo" and not procfs.is_virtual(n, prefixes)]
        if not tracked:
            tracked = [n for n in dev.keys() if n != "lo"]
        tracked = tracked[:24]

        self._update_iface_meta(now)
        self._update_lan_context(now)
        selected = self.selected_iface(dev)
        with self._lock:
            self._ifaces = self._ifaces  # 保留最近一次 meta

        # 先做端口/流向采样：这样本次采样点就能带上公网/内网速率
        interval = float(self.cfg.get("sample_interval", 5) or 5)
        if self.cfg.get("ports_enabled", True):
            if (now - self._last_port_ts) >= max(1.0, interval * 0.9):
                self._collect_ports(selected, now, ts, tracked)
        else:
            with self._lock:
                self._ports = []
                self._conns = 0
                self._peers = 0
            self._class_rates = {}
            self._class_ts = 0
            self._class_conns = {}
            self._services_by_iface = {}
            self._service_owner_supported = False
            self._service_unowned_conns = 0
            self._ss_error = None

        for iface in tracked:
            counters = dev[iface]
            prev = self._prev.get(iface)
            if prev is None:
                dt = 0.0
                drx = dtx = 0
                drx_pkt = dtx_pkt = 0
            else:
                dt = max(0.001, now - prev[0])
                drx = counters["rx_bytes"] - prev[1]
                dtx = counters["tx_bytes"] - prev[2]
                drx_pkt = counters["rx_packets"] - prev[3]
                dtx_pkt = counters["tx_packets"] - prev[4]
                if drx < 0 or dtx < 0:  # 计数器回绕/网卡重启
                    drx = max(0, drx)
                    dtx = max(0, dtx)
            self._prev[iface] = (
                now,
                counters["rx_bytes"],
                counters["tx_bytes"],
                counters["rx_packets"],
                counters["tx_packets"],
            )
            if prev is not None and dt > 0:
                rx_bps = drx / dt
                tx_bps = dtx / dt
                rx_pps = drx_pkt / dt
                tx_pps = dtx_pkt / dt
                self.store.insert_sample(
                    ts,
                    iface,
                    drx,
                    dtx,
                    rx_pps,
                    tx_pps,
                    counters["rx_bytes"],
                    counters["tx_bytes"],
                )
            else:
                rx_bps = tx_bps = rx_pps = tx_pps = 0.0

            fresh = self._class_ts and (ts - self._class_ts) <= max(2, int(interval * 2))
            cls_rates = self._class_rates.get(iface) if fresh else None
            class_available = cls_rates is not None
            cls_rates = dict(cls_rates or {})
            sample = {
                "ts": ts,
                "iface": iface,
                "rx_bps": float(rx_bps),
                "tx_bps": float(tx_bps),
                "rx_pps": float(rx_pps),
                "tx_pps": float(tx_pps),
                "rx_total": counters["rx_bytes"],
                "tx_total": counters["tx_bytes"],
                "rx_errs": counters["rx_errs"],
                "tx_errs": counters["tx_errs"],
                "rx_drop": counters["rx_drop"],
                "tx_drop": counters["tx_drop"],
                "rx_lan_bps": float(cls_rates.get("rx_lan_bps", 0.0)),
                "rx_wan_bps": float(cls_rates.get("rx_wan_bps", 0.0)),
                "tx_lan_bps": float(cls_rates.get("tx_lan_bps", 0.0)),
                "tx_wan_bps": float(cls_rates.get("tx_wan_bps", 0.0)),
                "class_available": class_available,
            }
            with self._lock:
                self._latest[iface] = sample
                series = self._series.get(iface)
                if series is None:
                    series = collections.deque(maxlen=360)
                    self._series[iface] = series
                series.append(
                    {
                        "ts": ts,
                        "rx_bps": float(rx_bps),
                        "tx_bps": float(tx_bps),
                        "rx_lan_bps": float(cls_rates.get("rx_lan_bps", 0.0)),
                        "rx_wan_bps": float(cls_rates.get("rx_wan_bps", 0.0)),
                        "tx_lan_bps": float(cls_rates.get("tx_lan_bps", 0.0)),
                        "tx_wan_bps": float(cls_rates.get("tx_wan_bps", 0.0)),
                        "class_available": class_available,
                    }
                )

        # 连接数分钟快照
        minute = ts - ts % 60
        if minute != self._last_conn_minute:
            self._last_conn_minute = minute
            counts = self._class_conns or {}
            self.store.insert_conn(
                minute,
                self._conns,
                self._peers,
                counts.get("conns_wan", 0),
                counts.get("peers_wan", 0),
                counts.get("conns_lan", 0),
                counts.get("peers_lan", 0),
            )

        # 风险评估：每 2 分钟刷新缓存，每小时落一条历史
        hour = ts // 3600
        if hour != self._last_risk_hour:
            self._last_risk_hour = hour
            self._compute_risk(selected, store_result=True)
        elif not self._risk_cache.get(selected) or now - self._risk_cache[selected]["_ts"] > 120:
            self._compute_risk(selected, store_result=False)
        self._maybe_alert(selected, now)

        if now - self._last_housekeeping > 6 * 3600:
            self._last_housekeeping = now
            try:
                self.store.housekeeping(int(now), self.cfg.snapshot())
            except Exception:  # noqa: BLE001
                self._log("housekeeping failed: %s" % traceback.format_exc(limit=2))

        with self._lock:
            self._last_sample_ts = ts

    # ------------------------------------------------------- lan classifier
    def _update_lan_context(self, now: float) -> None:
        if now - self._last_lan_ctx < 30 and self._last_lan_ctx:
            return
        try:
            peers, networks = procfs.lan_context()
            self._peer_classifier = PeerClassifier(peers, networks)
        except Exception:  # noqa: BLE001 - 分类上下文失败时退回地址规则
            self._peer_classifier = PeerClassifier()
        self._last_lan_ctx = now

    # ----------------------------------------------------------------- ports
    def _collect_ports(self, iface: str, now: float, ts: int, tracked=None) -> None:
        sockets, error = collect_sockets(classifier=self._peer_classifier)
        dt = float(now - self._last_port_ts) if self._last_port_ts else float(
            self.cfg.get("sample_interval", 5) or 5
        )
        self._last_port_ts = now
        if error:
            with self._lock:
                self._ports = []
                self._conns = 0
                self._peers = 0
            self._ss_error = error
            self._class_rates = {}
            self._class_ts = 0
            self._class_conns = {}
            self._services_by_iface = {}
            self._service_owner_supported = False
            self._service_unowned_conns = 0
            return
        self._ss_error = None
        result = self._port_tracker.update(
            sockets, dt, self._ip_iface or None, iface, classifier=self._peer_classifier
        )
        by_iface = result.get("by_iface") or {}

        # 每块网卡分别落一条 class_minute
        tracked_names = set(tracked or [])
        for name, entry in by_iface.items():
            if name == "__all__":
                continue
            if tracked_names and name not in tracked_names:
                continue
            self.store.insert_class(
                ts,
                name,
                entry.get("rx_lan_bytes", 0),
                entry.get("tx_lan_bytes", 0),
                entry.get("rx_wan_bytes", 0),
                entry.get("tx_wan_bytes", 0),
            )

        by_service = result.get("by_service") or {}
        for name, rows in by_service.items():
            if name in ("__all__", "all"):
                continue
            if tracked_names and name not in tracked_names:
                continue
            self.store.insert_services(ts, name, rows)

        rates = {}
        for name, entry in by_iface.items():
            rates[name] = {
                "rx_lan_bps": entry.get("rx_lan_bps", 0.0),
                "rx_wan_bps": entry.get("rx_wan_bps", 0.0),
                "tx_lan_bps": entry.get("tx_lan_bps", 0.0),
                "tx_wan_bps": entry.get("tx_wan_bps", 0.0),
            }
        # 没有连接的网卡也标记为"分类可用"，用 0 值表示真实无流量
        for name in (tracked or []):
            rates.setdefault(
                name,
                {"rx_lan_bps": 0.0, "rx_wan_bps": 0.0, "tx_lan_bps": 0.0, "tx_wan_bps": 0.0},
            )

        selected_entry = by_iface.get(iface) or {}
        ports = sorted(
            result["ports"].values(), key=lambda p: p.get("tx_bps", 0), reverse=True
        )
        with self._lock:
            self._ports = ports[:60]
            self._conns = result["conns"]
            self._peers = result["peers"]
            self._class_rates = rates
            self._class_ts = ts
            self._class_conns = {
                "conns_wan": selected_entry.get("conns_wan", 0),
                "peers_wan": selected_entry.get("peers_wan", 0),
                "conns_lan": selected_entry.get("conns_lan", 0),
                "peers_lan": selected_entry.get("peers_lan", 0),
            }
            self._services_by_iface = {
                name: [dict(row) for row in rows]
                for name, rows in by_service.items()
                if name not in ("__all__",)
            }
            self._service_owner_supported = bool(result.get("owner_supported"))
            self._service_unowned_conns = int(result.get("unowned_sockets") or 0)
        self.store.insert_ports(int(now), ports[:40])

    # ------------------------------------------------------------ iface meta
    def _update_iface_meta(self, now: float) -> None:
        if now - self._last_meta < 300 and self._ifaces:
            return
        self._last_meta = now
        try:
            self._ifaces = procfs.list_ifaces(self.cfg.get("exclude_iface_prefixes") or [])
        except Exception:  # noqa: BLE001
            self._ifaces = []
        mapping = {}
        for info in self._ifaces:
            for key in ("ipv4", "ipv6"):
                if info.get(key):
                    mapping[info[key]] = info.get("name")
        self._ip_iface = mapping

    # ------------------------------------------------------------------ risk
    def _compute_risk(self, iface: str, store_result: bool = False) -> dict:
        if not iface:
            return {
                "iface": "",
                "score": 0,
                "level": "low",
                "level_label": "无数据",
                "level_color": "#94a3b8",
                "summary": "尚未选择网卡。",
                "factors": [],
                "advice": [],
                "confidence": 0,
                "confidence_label": "无数据",
                "probability_band": "未知",
                "metrics": {},
            }
        risk_cfg = self.cfg.section("risk")
        sustained_bps = float(risk_cfg.get("sustained_tx_mbps", 8.0)) * 1e6 / 8.0
        stats = self.store.risk_stats(iface, int(time.time()), sustained_bps)
        with self._lock:
            if str(iface) == ALL_IFACE:
                latest = self._aggregate_latest() or {}
                live = {
                    "ports": [],
                    "conns": self._conns,
                    "peers": self._peers,
                    "tx_bps": latest.get("tx_bps", 0),
                    "rx_bps": latest.get("rx_bps", 0),
                }
            else:
                live = {
                    "ports": [dict(p) for p in self._ports],
                    "conns": self._conns,
                    "peers": self._peers,
                    "tx_bps": (self._latest.get(iface) or {}).get("tx_bps", 0),
                    "rx_bps": (self._latest.get(iface) or {}).get("rx_bps", 0),
                }
        self._risk_engine.cfg = risk_cfg
        report = self._risk_engine.evaluate(iface, stats, live)
        report["_ts"] = time.time()
        with self._lock:
            self._risk_cache[iface] = report
        if store_result:
            import json

            self.store.insert_risk(
                int(time.time()),
                iface,
                report["score"],
                report["level"],
                json.dumps(
                    {
                        "score": report["score"],
                        "level": report["level"],
                        "summary": report["summary"],
                    },
                    ensure_ascii=False,
                ),
            )
        return {k: v for k, v in report.items() if not k.startswith("_")}

    def _maybe_alert(self, iface: str, now: float) -> None:
        alerts = self.cfg.section("alerts")
        if not alerts.get("enabled", True):
            return
        report = self._risk_cache.get(iface)
        if not report:
            return
        metrics = report.get("metrics") or {}
        day_gb = float(metrics.get("effective_daily_upload_gb") or 0)
        score = float(report.get("score") or 0)
        cooldown = float(alerts.get("cooldown_minutes", 180)) * 60
        checks = [
            (
                "daily_upload",
                day_gb >= float(alerts.get("daily_upload_gb", 60)),
                "[%s] 日上行已达 %.1f GB，超过告警阈值 %.0f GB"
                % (iface, day_gb, float(alerts.get("daily_upload_gb", 60))),
                "warning",
            ),
            (
                "risk",
                score >= float(alerts.get("risk_score", 55)),
                "[%s] PCDN 风险分 %.0f，超过告警阈值 %.0f"
                % (iface, score, float(alerts.get("risk_score", 55))),
                "critical" if report.get("level") == "critical" else "warning",
            ),
        ]
        for kind, triggered, message, level in checks:
            if not triggered:
                continue
            last = self._alert_state.get(kind, 0)
            if now - last < cooldown:
                continue
            self._alert_state[kind] = now
            self.store.add_event(int(now), level, kind, message)
            self._log("alert: %s" % message)

    # ------------------------------------------------------------------ misc
    def _log(self, message: str) -> None:
        if self.logger:
            try:
                self.logger(message)
            except Exception:  # noqa: BLE001
                pass


def ss_status() -> dict:
    return {"available": ss_available()}
