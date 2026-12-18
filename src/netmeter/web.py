"""内置 HTTP 服务：静态页面 + JSON API。"""

from __future__ import annotations

import csv
import hmac
import io
import json
import mimetypes
import os
import socketserver
import threading
import time
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import __version__
from .config import valid_access_token
from .store import local_midnight, local_month_start

STATIC_DIR = Path(__file__).resolve().parent / "static"
APP_PREFIX = "/app/netmeter"

BUCKETS = (60, 300, 900, 1800, 3600, 10800, 21600, 43200, 86400)


def public_config(cfg) -> dict:
    """返回给浏览器的配置：不回传访问令牌。"""
    data = cfg.snapshot()
    data["token"] = ""
    data["token_set"] = bool(str(cfg.get("token") or ""))
    return data


def auto_bucket(span: int) -> int:
    if span <= 3600:
        return 60
    if span <= 6 * 3600:
        return 300
    if span <= 2 * 86400:
        return 900
    if span <= 7 * 86400:
        return 3600
    if span <= 31 * 86400:
        return 6 * 3600
    return 86400


def parse_ts(value, default=None):
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(str(value), fmt).timestamp())
        except ValueError:
            continue
    return default


class App:
    def __init__(self, cfg, store, sampler) -> None:
        self.cfg = cfg
        self.store = store
        self.sampler = sampler
        self.started_at = time.time()
        self.login_failures = {}
        self.login_lock = threading.Lock()

    # ------------------------------------------------------------------ data
    def iface(self, value=None) -> str:
        if value:
            return str(value)
        return self.sampler.selected_iface()

    def status(self) -> dict:
        snap = self.sampler.snapshot()
        rates = snap.get("latest_all") or {}
        interfaces = []
        for info in snap.get("interfaces") or []:
            item = dict(info)
            live = rates.get(item.get("name")) or {}
            item["rx_bps"] = live.get("rx_bps", 0)
            item["tx_bps"] = live.get("tx_bps", 0)
            interfaces.append(item)
        interval = float(self.cfg.get("sample_interval", 5) or 5)
        last = snap.get("last_sample_ts") or 0
        return {
            "app": "netmeter",
            "version": __version__,
            "now": int(time.time()),
            "started_at": int(self.started_at),
            "uptime_s": int(time.time() - self.started_at),
            "sample_interval": interval,
            "ports_enabled": bool(self.cfg.get("ports_enabled", True)),
            "ss_available": snap.get("ss_error") is None,
            "ss_error": snap.get("ss_error"),
            "collecting": bool(last and time.time() - last < max(30, interval * 4)),
            "last_sample_ts": last,
            "class_available": snap.get("class_available", False),
            "services_supported": bool(snap.get("service_owner_supported")),
            "iface": snap.get("iface"),
            "interfaces": interfaces,
            "data_dir": str(self.cfg.dir),
            "db": self.store.stats(),
            "timezone": time.strftime("%Z"),
            "tz_offset_min": int(-time.timezone / 60) if not time.daylight else int(-time.altzone / 60),
        }

    @staticmethod
    def class_summary(sample) -> dict:
        sample = sample or {}
        rx = float(sample.get("rx_bps") or 0)
        tx = float(sample.get("tx_bps") or 0)
        available = bool(sample.get("class_available"))
        rx_lan = float(sample.get("rx_lan_bps") or 0)
        rx_wan = float(sample.get("rx_wan_bps") or 0)
        tx_lan = float(sample.get("tx_lan_bps") or 0)
        tx_wan = float(sample.get("tx_wan_bps") or 0)
        return {
            "available": available,
            "rx_wan_bps": rx_wan,
            "rx_lan_bps": rx_lan,
            "rx_unclassified_bps": max(0.0, rx - rx_lan - rx_wan),
            "tx_wan_bps": tx_wan,
            "tx_lan_bps": tx_lan,
            "tx_unclassified_bps": max(0.0, tx - tx_lan - tx_wan),
            "rx_total_bps": rx,
            "tx_total_bps": tx,
        }

    def live(self, iface: str) -> dict:
        snap = self.sampler.snapshot(iface)
        now = int(time.time())
        today = self.store.totals(iface, local_midnight(now), now + 60)
        series = snap.get("series") or []
        if not series:
            series = self.store.recent_samples(iface, 180)
        risk = self.sampler.risk(iface)
        return {
            "iface": iface,
            "now": snap.get("latest"),
            "class": self.class_summary(snap.get("latest")),
            "series": series,
            "ports": snap.get("ports")[:25],
            "conns": snap.get("conns"),
            "peers": snap.get("peers"),
            "ss_error": snap.get("ss_error"),
            "error": snap.get("error"),
            "today": today,
            "risk": {
                "score": risk.get("score"),
                "level": risk.get("level"),
                "level_label": risk.get("level_label"),
                "level_color": risk.get("level_color"),
                "summary": risk.get("summary"),
            },
        }

    def range(self, iface: str, start: int, end: int, bucket: int | None) -> dict:
        span = max(1, end - start)
        chosen = int(bucket) if bucket else auto_bucket(span)
        if chosen not in BUCKETS:
            chosen = min(BUCKETS, key=lambda b: abs(b - chosen))
        series = self.store.series(iface, start, end, chosen)
        totals = self.store.totals(iface, start, end)
        ports = self.store.ports_range(start, end, 40)
        return {
            "iface": iface,
            "start": start,
            "end": end,
            "bucket": chosen,
            "totals": totals,
            "series": series,
            "ports": ports,
        }

    def daily(self, iface: str, days: int) -> dict:
        days = max(1, min(400, int(days)))
        rows = self.store.daily(iface, days)
        return {"iface": iface, "days": days, "rows": rows}

    def monthly(self, iface: str, months: int) -> dict:
        months = max(1, min(13, int(months)))
        rows = self.store.monthly(iface, months)
        return {"iface": iface, "months": months, "rows": rows}

    def risk(self, iface: str, history_hours: int) -> dict:
        report = self.sampler.risk(iface, max_age=0)
        history = self.store.risk_history(iface, max(1, min(720, history_hours)))
        events = self.store.events(80)
        report["history"] = history
        report["events"] = events
        report["disclaimer"] = (
            "本评估基于公开可见的 PCDN 识别特征做启发式建模，阈值可在「设置」中调整；"
            "运营商真实判定模型与阈值并不公开，结果仅用于自查参考。"
        )
        return report

    def ports(self, iface: str, window: int) -> dict:
        now = int(time.time())
        window = max(60, min(30 * 86400, int(window)))
        snap = self.sampler.snapshot(iface)
        return {
            "iface": iface,
            "window": window,
            "live": snap.get("ports") or [],
            "conns": snap.get("conns"),
            "peers": snap.get("peers"),
            "ss_error": snap.get("ss_error"),
            "range": self.store.ports_range(now - window, now + 60, 80),
        }

    def services(self, iface: str, window: int) -> dict:
        now = int(time.time())
        window = max(60, min(30 * 86400, int(window)))
        start = now - window
        end = now + 60
        snap = self.sampler.snapshot(iface)
        live = snap.get("services") or []
        latest = snap.get("latest") or {}
        iface_tx_bps = float(latest.get("tx_bps") or 0)
        live_tx_bps = sum(float(row.get("tx_bps") or 0) for row in live)
        live_coverage = (live_tx_bps / iface_tx_bps) if iface_tx_bps > 0 else None
        if live_coverage is not None:
            live_coverage = min(1.0, max(0.0, live_coverage))
        range_rows = self.store.service_totals(iface, start, end, 60)
        attributed = self.store.service_traffic(iface, start, end)
        totals = self.store.totals(iface, start, end)
        range_total_tx = int(totals.get("tx_bytes") or 0)
        range_attr_tx = int(attributed.get("tx_bytes") or 0)
        range_coverage = (range_attr_tx / range_total_tx) if range_total_tx > 0 else None
        if range_coverage is not None:
            range_coverage = min(1.0, max(0.0, range_coverage))
        return {
            "iface": iface,
            "window": window,
            "start": start,
            "end": now,
            "live": live,
            "live_tx_bps": live_tx_bps,
            "iface_tx_bps": iface_tx_bps,
            "live_coverage": live_coverage,
            "range": range_rows,
            "range_attributed_tx_bytes": range_attr_tx,
            "range_total_tx_bytes": range_total_tx,
            "range_coverage": range_coverage,
            "owner_supported": bool(snap.get("service_owner_supported")),
            "unowned_conns": int(snap.get("service_unowned_conns") or 0),
            "ss_error": snap.get("ss_error"),
        }

    def port_lookup(self, port: int, start: int, end: int) -> dict:
        span = max(1, end - start)
        bucket = auto_bucket(span)
        data = self.store.port_range(port, start, end)
        data["bucket"] = bucket
        data["series"] = (
            self.store.port_series(port, start, end, bucket) if data.get("found") else []
        )
        return data

    def port_series(self, port: int, hours: int, bucket: int | None) -> dict:
        hours = max(1, min(30 * 24, int(hours)))
        end = int(time.time()) + 60
        start = end - hours * 3600
        chosen = int(bucket) if bucket else auto_bucket(end - start)
        return {
            "port": port,
            "start": start,
            "end": end,
            "bucket": chosen,
            "series": self.store.port_series(port, start, end, chosen),
        }

    def export_csv(self, iface: str, start: int, end: int, granularity: str) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        if granularity == "day":
            writer.writerow(
                [
                    "day",
                    "iface",
                    "download_bytes",
                    "upload_bytes",
                    "download_wan_bytes",
                    "download_lan_bytes",
                    "upload_wan_bytes",
                    "upload_lan_bytes",
                    "peak_upload_bps",
                    "minutes",
                ]
            )
            start_day = time.strftime("%Y-%m-%d", time.localtime(start))
            end_day = time.strftime("%Y-%m-%d", time.localtime(end))
            for row in self.store.daily(iface, 400):
                if not (start_day <= row["day"] <= end_day):
                    continue
                writer.writerow(
                    [
                        row["day"],
                        iface,
                        row["rx_bytes"],
                        row["tx_bytes"],
                        row.get("rx_wan_bytes", 0),
                        row.get("rx_lan_bytes", 0),
                        row.get("tx_wan_bytes", 0),
                        row.get("tx_lan_bytes", 0),
                        int(row["peak_tx_bps"]),
                        row["minutes"],
                    ]
                )
        elif granularity == "month":
            writer.writerow(
                [
                    "month",
                    "iface",
                    "download_bytes",
                    "upload_bytes",
                    "download_wan_bytes",
                    "download_lan_bytes",
                    "upload_wan_bytes",
                    "upload_lan_bytes",
                    "peak_upload_bps",
                    "minutes",
                ]
            )
            start_month = time.strftime("%Y-%m", time.localtime(start))
            end_month = time.strftime("%Y-%m", time.localtime(end))
            for row in self.store.monthly(iface, 13):
                if not (start_month <= row["month"] <= end_month):
                    continue
                writer.writerow(
                    [
                        row["month"],
                        iface,
                        row["rx_bytes"],
                        row["tx_bytes"],
                        row.get("rx_wan_bytes", 0),
                        row.get("rx_lan_bytes", 0),
                        row.get("tx_wan_bytes", 0),
                        row.get("tx_lan_bytes", 0),
                        int(row["peak_tx_bps"]),
                        row["minutes"],
                    ]
                )
        else:
            bucket = auto_bucket(max(1, end - start))
            writer.writerow(
                [
                    "timestamp",
                    "datetime",
                    "iface",
                    "download_bytes",
                    "upload_bytes",
                    "download_wan_bytes",
                    "download_lan_bytes",
                    "upload_wan_bytes",
                    "upload_lan_bytes",
                    "peak_download_bps",
                    "peak_upload_bps",
                ]
            )
            for row in self.store.series(iface, start, end, bucket):
                writer.writerow(
                    [
                        row["t"],
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["t"])),
                        iface,
                        row["rx_bytes"],
                        row["tx_bytes"],
                        row.get("rx_wan_bytes", 0),
                        row.get("rx_lan_bytes", 0),
                        row.get("tx_wan_bytes", 0),
                        row.get("tx_lan_bytes", 0),
                        int(row["peak_rx_bps"]),
                        int(row["peak_tx_bps"]),
                    ]
                )
        return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    server_version = "NetMeter/%s" % __version__
    protocol_version = "HTTP/1.1"
    app = None  # type: App

    # ---------------------------------------------------------------- helpers
    def log_message(self, fmt, *args):  # noqa: A003 - 覆盖父类
        if os.environ.get("NETMETER_HTTP_LOG"):
            super().log_message(fmt, *args)

    def _query(self) -> dict:
        parsed = urlparse(self.path)
        return {k: v[-1] for k, v in parse_qs(parsed.query).items()}

    def _cookies(self) -> dict:
        result = {}
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key:
                result[key] = value
        return result

    def _authorized(self, query: dict) -> bool:
        token = str(self.app.cfg.get("token") or "")
        if not token:
            return False
        given = (
            query.get("token")
            or self.headers.get("X-Auth-Token")
            or unquote(self._cookies().get("netmeter_token") or "")
            or ""
        )
        return bool(given) and hmac.compare_digest(str(given), token)

    def _same_origin(self) -> bool:
        # 只信任浏览器的 Sec-Fetch-Site 判定。手机 App / WebView 可能发送
        # Origin: null 或与端口服务不同的 Origin，按 Origin 拦截会误伤。
        # 现代浏览器跨站 POST 会带 Sec-Fetch-Site: cross-site；旧浏览器则由
        # SameSite=Lax Cookie 兜底。
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        return site != "cross-site"

    def _client_key(self) -> str:
        addr = self.client_address
        return str(addr[0]) if isinstance(addr, tuple) else "unix"

    def _login_limited(self) -> bool:
        ip = self._client_key()
        now = time.time()
        with self.app.login_lock:
            attempts = [t for t in self.app.login_failures.get(ip, []) if now - t < 300]
            self.app.login_failures[ip] = attempts
            return len(attempts) >= 5

    def _login_failed(self) -> None:
        ip = self._client_key()
        with self.app.login_lock:
            self.app.login_failures.setdefault(ip, []).append(time.time())

    def _send(self, status: int, body: bytes, content_type: str, extra=None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; base-uri 'none'",
        )
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, status: int = 200, extra=None) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra)

    def send_error_json(self, status: int, message: str) -> None:
        self.send_json({"ok": False, "error": message}, status=status)

    # ------------------------------------------------------------------ verbs
    def do_GET(self):  # noqa: N802
        try:
            self._route_get()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self.send_error_json(500, "内部错误，请查看服务日志")

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def do_POST(self):  # noqa: N802
        try:
            self._route_post()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self.send_error_json(500, "内部错误，请查看服务日志")

    def _route_get(self):  # noqa: C901 - 路由表
        parsed = urlparse(self.path)
        path = parsed.path
        query = self._query()
        base_href = "/"

        # 统一网关下始终以 /app/netmeter/ 为基准，即使入口地址没有尾斜杠，
        # 也让 static/app.js、样式等相对资源解析到网关前缀内。直接返回页面，
        # 不依赖 302 跳转（部分手机 WebView/网关不会按预期跟随）。
        if path == APP_PREFIX or path.startswith(APP_PREFIX + "/"):
            base_href = APP_PREFIX + "/"
        if path == APP_PREFIX or path == APP_PREFIX + "/":
            path = "/"
        elif path.startswith(APP_PREFIX + "/"):
            path = path[len(APP_PREFIX):] or "/"

        if path == "/api/health":
            self.send_json({"ok": True, "version": __version__, "ts": int(time.time())})
            return

        if path == "/api/session":
            app = self.app
            token = str(app.cfg.get("token") or "")
            self.send_json({
                "ok": True,
                "version": __version__,
                "authenticated": self._authorized(query),
                "token_required": bool(token),
            })
            return

        if path.startswith("/api/"):
            if not self._authorized(query):
                self.send_error_json(401, "缺少或错误的访问令牌")
                return
        app = self.app

        if path in ("/", "/index.html"):
            extra = {}
            token = str(app.cfg.get("token") or "")
            if token and query.get("token") and hmac.compare_digest(query["token"], token):
                extra["Set-Cookie"] = (
                    "netmeter_token=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
                    % quote(token, safe="")
                )
            self._serve_static("index.html", extra, base_href=base_href)
            return
        if path.startswith("/static/"):
            self._serve_static(path[len("/static/"):])
            return
        if path == "/favicon.ico":
            self._serve_static("icon_64.png")
            return

        if path == "/api/status":
            self.send_json(app.status())
            return
        if path == "/api/live":
            self.send_json(app.live(app.iface(query.get("iface"))))
            return
        if path == "/api/range":
            iface = app.iface(query.get("iface"))
            now = int(time.time())
            end = parse_ts(query.get("end"), now)
            start = parse_ts(query.get("start"), end - 3600)
            if end <= start:
                self.send_error_json(400, "结束时间必须晚于开始时间")
                return
            if end - start > 400 * 86400:
                self.send_error_json(400, "时间跨度不能超过 400 天")
                return
            bucket = query.get("bucket")
            bucket = int(bucket) if bucket and bucket.isdigit() else None
            self.send_json(app.range(iface, start, end, bucket))
            return
        if path == "/api/daily":
            days = query.get("days", "30")
            self.send_json(app.daily(app.iface(query.get("iface")), int(days) if days.isdigit() else 30))
            return
        if path == "/api/monthly":
            months = query.get("months", "12")
            self.send_json(
                app.monthly(app.iface(query.get("iface")), int(months) if months.isdigit() else 12)
            )
            return
        if path == "/api/risk":
            hours = query.get("history_hours", "72")
            self.send_json(
                app.risk(
                    app.iface(query.get("iface")),
                    int(hours) if hours.isdigit() else 72,
                )
            )
            return
        if path == "/api/ports":
            window = query.get("window", "3600")
            self.send_json(
                app.ports(
                    app.iface(query.get("iface")),
                    int(window) if window.isdigit() else 3600,
                )
            )
            return
        if path == "/api/services":
            window = query.get("window", "86400")
            self.send_json(
                app.services(
                    app.iface(query.get("iface")),
                    int(window) if window.isdigit() else 86400,
                )
            )
            return
        if path == "/api/port_range":
            port = query.get("port", "0")
            if not port.isdigit() or not (1 <= int(port) <= 65535):
                self.send_error_json(400, "端口号需在 1~65535 之间")
                return
            end = parse_ts(query.get("end"), int(time.time()))
            start = parse_ts(query.get("start"), end - 3600)
            if end <= start:
                self.send_error_json(400, "结束时间必须晚于开始时间")
                return
            self.send_json(app.port_lookup(int(port), start, end))
            return
        if path == "/api/port_series":
            port = query.get("port", "0")
            hours = query.get("hours", "6")
            bucket = query.get("bucket")
            bucket = int(bucket) if bucket and bucket.isdigit() else None
            self.send_json(
                app.port_series(
                    int(port) if port.isdigit() else 0,
                    int(hours) if hours.isdigit() else 6,
                    bucket,
                )
            )
            return
        if path == "/api/config":
            self.send_json(
                {
                    "config": public_config(app.cfg),
                    "data_dir": str(app.cfg.dir),
                    "version": __version__,
                    "ss_available": app.sampler.snapshot().get("ss_error") is None,
                    "timezone": time.strftime("%Z"),
                }
            )
            return
        if path == "/api/export.csv":
            iface = app.iface(query.get("iface"))
            end = parse_ts(query.get("end"), int(time.time()))
            start = parse_ts(query.get("start"), end - 86400)
            granularity = query.get("granularity", "minute")
            if granularity not in ("minute", "day", "month"):
                granularity = "minute"
            body = app.export_csv(iface, start, end, granularity)
            filename = "netmeter-%s-%s.csv" % (iface or "all", granularity)
            self._send(
                200,
                ("\ufeff" + body).encode("utf-8"),
                "text/csv; charset=utf-8",
                {"Content-Disposition": 'attachment; filename="%s"' % filename},
            )
            return
        if path == "/api/events":
            self.send_json({"events": app.store.events(200)})
            return
        self.send_error_json(404, "未知接口: %s" % path)

    def _route_post(self):  # noqa: C901
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith(APP_PREFIX + "/"):
            path = path[len(APP_PREFIX):] or "/"
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1024 * 256:
            self.send_error_json(413, "请求体过大")
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            self.send_error_json(400, "请求体不是合法 JSON")
            return
        query = self._query()
        if path.startswith("/api/") and path not in ("/api/login", "/api/logout") and not self._same_origin():
            self.send_error_json(403, "跨站请求被拒绝")
            return
        if path == "/api/login":
            if self._login_limited():
                self.send_error_json(429, "登录尝试过多，请 5 分钟后再试")
                return
            given = str(payload.get("token") or "")
            token = str(self.app.cfg.get("token") or "")
            if token and given and hmac.compare_digest(given, token):
                with self.app.login_lock:
                    self.app.login_failures.pop(self.client_address[0], None)
                self.send_json({"ok": True}, extra={
                    "Set-Cookie": "netmeter_token=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
                    % quote(token, safe="")
                })
            else:
                self._login_failed()
                self.send_error_json(401, "访问令牌不正确")
            return
        if path == "/api/logout":
            self.send_json({"ok": True}, extra={
                "Set-Cookie": "netmeter_token=; Path=/; Max-Age=0"
            })
            return
        if path.startswith("/api/") and not self._authorized(query):
            self.send_error_json(401, "缺少或错误的访问令牌")
            return

        if path == "/api/password":
            current = str(payload.get("current") or "")
            new = str(payload.get("new") or "")
            token = str(self.app.cfg.get("token") or "")
            if not current or not token or not hmac.compare_digest(current, token):
                self.send_error_json(403, "当前访问密码不正确")
                return
            if not valid_access_token(new):
                self.send_error_json(400, "新访问密码至少 6 位，且必须同时包含字母和数字")
                return
            if hmac.compare_digest(new, token):
                self.send_error_json(400, "新访问密码不能与当前密码相同")
                return
            self.app.cfg.update({"token": new})
            self.send_json({"ok": True}, extra={
                "Set-Cookie": "netmeter_token=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
                % quote(new, safe="")
            })
            return
        if path == "/api/config":
            try:
                patch = sanitize_config_patch(payload)
            except ValueError as exc:
                self.send_error_json(400, str(exc))
                return
            merged = self.app.cfg.update(patch)
            self.app.sampler.wake()
            extra = {}
            token = str(merged.get("token") or "")
            if token:
                extra["Set-Cookie"] = (
                    "netmeter_token=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
                    % quote(token, safe="")
                )
            else:
                extra["Set-Cookie"] = "netmeter_token=; Path=/; Max-Age=0"
            self.send_json({"ok": True, "config": public_config(self.app.cfg)}, extra=extra)
            return
        if path == "/api/sample":
            self.app.sampler.wake()
            self.send_json({"ok": True, "message": "已触发采样"})
            return
        self.send_error_json(404, "未知接口: %s" % path)

    # ----------------------------------------------------------------- static
    def _serve_static(self, rel: str, extra=None, base_href: str = "/") -> None:
        rel = rel.split("?", 1)[0]
        try:
            target = (STATIC_DIR / rel).resolve()
        except OSError:
            self.send_error_json(404, "未找到")
            return
        if not str(target).startswith(str(STATIC_DIR)) or not target.is_file():
            self.send_error_json(404, "未找到")
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix in (".html", ".css", ".js", ".svg", ".json"):
            ctype += "; charset=utf-8"
        try:
            body = target.read_bytes()
        except OSError:
            self.send_error_json(500, "读取文件失败")
            return
        if target.name == "index.html":
            body = body.replace(b"__BASE_HREF__", str(base_href).encode("utf-8"))
        self._send(200, body, ctype, extra)


def sanitize_config_patch(payload: dict) -> dict:
    """只接受已知字段，并做基本类型/范围校验。"""
    if not isinstance(payload, dict):
        raise ValueError("配置必须是 JSON 对象")
    allowed = {
        "iface",
        "sample_interval",
        "bind",
        "port",
        "ports_enabled",
        "exclude_iface_prefixes",
        "raw_retention_days",
        "minute_retention_days",
        "port_retention_days",
        "conn_retention_days",
        "risk",
        "alerts",
        "token",
    }
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ValueError("未知配置项：%s" % "、".join(unknown))
    patch = dict(payload)
    if "sample_interval" in patch:
        try:
            value = int(patch["sample_interval"])
        except (TypeError, ValueError):
            raise ValueError("采样间隔必须是整数秒")
        if not 1 <= value <= 300:
            raise ValueError("采样间隔需在 1~300 秒之间")
        patch["sample_interval"] = value
    if "port" in patch:
        try:
            value = int(patch["port"])
        except (TypeError, ValueError):
            raise ValueError("端口必须是整数")
        if not 1 <= value <= 65535:
            raise ValueError("端口需在 1~65535 之间")
        patch["port"] = value
    for key in ("raw_retention_days", "minute_retention_days", "port_retention_days", "conn_retention_days"):
        if key in patch:
            try:
                value = int(patch[key])
            except (TypeError, ValueError):
                raise ValueError("%s 必须是整数" % key)
            if value < 1:
                raise ValueError("%s 必须 ≥ 1" % key)
            patch[key] = value
    if "risk" in patch and not isinstance(patch["risk"], dict):
        raise ValueError("risk 必须是对象")
    if "alerts" in patch and not isinstance(patch["alerts"], dict):
        raise ValueError("alerts 必须是对象")
    if "token" in patch:
        value = str(patch.get("token") or "").strip()
        if not value:
            # 留空表示不修改，绝不允许清空成免密
            patch.pop("token", None)
        elif not valid_access_token(value):
            raise ValueError("访问令牌至少 6 位，且必须同时包含字母和数字")
        else:
            patch["token"] = value
    return patch


class ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def _handler_for(app):
    return type("BoundHandler", (Handler,), {"app": app})


def make_server(cfg, store, sampler, host: str | None = None, port: int | None = None, app=None):
    app = app or App(cfg, store, sampler)
    handler = _handler_for(app)
    host = host or str(cfg.get("bind", "0.0.0.0"))
    port = int(cfg.get("port", 18473)) if port is None else int(port)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd, app


def make_unix_server(cfg, store, sampler, socket_path, app=None):
    """统一网关入口：在 target/app.sock 提供同一个 HTTP 应用。"""
    app = app or App(cfg, store, sampler)
    handler = _handler_for(app)
    path = Path(socket_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists() or path.is_symlink():
            path.unlink()
    except OSError:
        pass
    httpd = ThreadingUnixHTTPServer(str(path), handler)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return httpd, app
