"""日摊 · 内置 HTTP 服务（静态页面 + JSON API）。

只依赖 Python 标准库。为了让 fnOS 的 iframe 入口、手机浏览器和老旧
WebView 都能正常使用，接口保持简单：JSON in / JSON out，静态资源
同源提供，不引用任何 CDN。
"""

from __future__ import annotations

import csv
import io
import json
import mimetypes
import os
import re
import socket
import time
import traceback
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__, calc

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_BODY = 4 * 1024 * 1024

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
    ".webmanifest": "application/manifest+json",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, fields: Optional[Dict[str, str]] = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.fields = fields or {}


class App:
    """把存储层与计算引擎组装成前端需要的形状。"""

    def __init__(self, store, today_fn: Optional[Callable[[], date]] = None) -> None:
        self.store = store
        self.today_fn = today_fn or date.today

    # ------------------------------------------------------------------ 读取
    def meta(self) -> Dict[str, Any]:
        settings = self.store.get_settings()
        tags = settings.get("tags") or calc.default_tags()
        return {
            "app": calc.APP_ID,
            "name": calc.APP_NAME,
            "version": __version__,
            "categories": [
                {
                    "key": tag["key"],
                    "label": tag["label"],
                    "icon": tag.get("icon") or "other",
                    "children": list(tag.get("children") or []),
                }
                for tag in tags
            ],
            "tags": tags,
            "life_units": [{"key": key, "label": label} for key, label in calc.LIFE_UNITS.items()],
            "payback_modes": [
                {"key": "usage", "label": calc.PAYBACK_MODES["usage"], "hint": "按已用天数占预计寿命的比例回本"},
                {"key": "saving", "label": calc.PAYBACK_MODES["saving"], "hint": "按每天比替代方案省下的钱回本"},
            ],
            "defaults": settings,
            "today": self.today_fn().isoformat(),
        }

    def computed_items(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        settings = self.store.get_settings()
        today = self.today_fn()
        return [calc.compute_item(item, today=today, settings=settings) for item in self.store.list_items(include_archived)]

    def overview(self, include_archived: bool = False) -> Dict[str, Any]:
        items = self.computed_items(include_archived)
        settings = self.store.get_settings()
        return {
            "items": items,
            "summary": calc.summarize(items),
            "settings": settings,
            "meta": self.meta(),
        }

    def detail(self, item_id: str) -> Dict[str, Any]:
        raw = self.store.get_item(item_id)
        if raw is None:
            raise ApiError(404, "这件东西不存在，可能已经被删除了")
        settings = self.store.get_settings()
        today = self.today_fn()
        computed = calc.compute_item(raw, today=today, settings=settings)
        return {
            "item": computed,
            "series": calc.timeline(computed, points=72, today=today),
        }

    # ------------------------------------------------------------------ 写入
    def create(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            raw = self.store.create_item(payload)
        except calc.ValidationError as exc:
            raise ApiError(422, exc.message, exc.fields)
        return calc.compute_item(raw, today=self.today_fn(), settings=self.store.get_settings())

    def update(self, item_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            raw = self.store.update_item(item_id, payload)
        except calc.ValidationError as exc:
            raise ApiError(422, exc.message, exc.fields)
        if raw is None:
            raise ApiError(404, "这件东西不存在，可能已经被删除了")
        return calc.compute_item(raw, today=self.today_fn(), settings=self.store.get_settings())

    def set_archived(self, item_id: str, archived: bool) -> Dict[str, Any]:
        raw = self.store.set_archived(item_id, archived)
        if raw is None:
            raise ApiError(404, "这件东西不存在，可能已经被删除了")
        return calc.compute_item(raw, today=self.today_fn(), settings=self.store.get_settings())

    def preview(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        try:
            normalized = calc.normalize_item(payload, self.store.get_settings())
        except calc.ValidationError as exc:
            raise ApiError(422, exc.message, exc.fields)
        return calc.compute_item(normalized, today=self.today_fn(), settings=self.store.get_settings())

    def export_json(self) -> Dict[str, Any]:
        return self.store.export_data()

    def export_csv(self) -> str:
        buffer = io.StringIO()
        buffer.write("\ufeff")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(
            [
                "名称",
                "一级标签",
                "二级标签",
                "购买日期",
                "价格(元)",
                "残值(元)",
                "预计使用",
                "已用天数",
                "日折旧(元)",
                "日电费(元)",
                "计费方式",
                "用电时段",
                "日均总成本(元)",
                "累计成本(元)",
                "回本口径",
                "已回本(元)",
                "回本进度",
                "预计回本日",
                "备注",
            ]
        )
        settings = self.store.get_settings()
        for item in self.computed_items(include_archived=True):
            c = item["calc"]
            writer.writerow(
                [
                    item["name"],
                    calc.category_label(item.get("category"), settings),
                    item.get("subcategory") or "",
                    item["purchase_date"],
                    "%.2f" % calc.to_float(item["price"]),
                    "%.2f" % calc.to_float(item["residual"]),
                    "%g%s" % (calc.to_float(item["life_value"]), calc.LIFE_UNITS.get(item["life_unit"], "天")),
                    c["days_owned"],
                    "%.2f" % c["daily_depreciation"],
                    "%.2f" % c["daily_electricity_cost"],
                    {
                        "tou-window": "峰谷（按时段）",
                        "tou-average": "峰谷（全天平均）",
                        "flat": "固定单价",
                        "off": "未用电",
                    }.get(c.get("tariff_mode", "flat"), c.get("tariff_mode", "")),
                    c.get("electricity_start_time") or "",
                    "%.2f" % c["daily_total_cost"],
                    "%.2f" % c["accrued_total_cost"],
                    calc.PAYBACK_MODES.get(c["payback_mode"], c["payback_mode"]),
                    "%.2f" % c["paid_back_amount"],
                    "%.1f%%" % (c["payback_ratio"] * 100),
                    c["payback_date"] or "",
                    item.get("note") or "",
                ]
            )
        return buffer.getvalue()

    def import_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        mode = str(payload.get("mode") or "merge")
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        try:
            result = self.store.import_data(data, mode=mode)
        except calc.ValidationError as exc:
            raise ApiError(422, exc.message, exc.fields)
        return result


class Handler(BaseHTTPRequestHandler):
    server_version = "DailyCost/%s" % __version__
    protocol_version = "HTTP/1.1"
    app: App = None  # type: ignore[assignment]

    # ------------------------------------------------------------------ 日志
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if os.environ.get("DAILYCOST_HTTP_LOG"):
            super().log_message(fmt, *args)

    # ------------------------------------------------------------------ 响应
    def _send_bytes(
        self,
        body: bytes,
        status: int = 200,
        content_type: str = "application/octet-stream",
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'self'",
        )
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, data: Any, status: int = 200, headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        merged = {"Cache-Control": "no-store"}
        merged.update(headers or {})
        self._send_bytes(body, status, "application/json; charset=utf-8", merged)

    def _error(self, status: int, message: str, fields: Optional[Dict[str, str]] = None) -> None:
        payload: Dict[str, Any] = {"error": message}
        if fields:
            payload["fields"] = fields
        self._send_json(payload, status)

    # ------------------------------------------------------------------ 请求体
    def parse_request(self) -> bool:
        # 同一个 keep-alive 连接会复用 Handler 实例，必须按请求重置缓冲，
        # 否则上一个请求的 body 会被下一个请求误用。
        self._raw_body: Optional[bytes] = None
        self._body_data: Optional[Dict[str, Any]] = None
        return super().parse_request()

    def _read_body(self) -> bytes:
        if self._raw_body is not None:
            return self._raw_body
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self._raw_body = b""
            return self._raw_body
        try:
            length = int(length_header)
        except ValueError:
            raise ApiError(400, "Content-Length 不正确")
        if length > MAX_BODY:
            raise ApiError(413, "请求内容太大")
        self._raw_body = self.rfile.read(length) if length else b""
        return self._raw_body

    def _body(self) -> Dict[str, Any]:
        if self._body_data is not None:
            return self._body_data
        if self.headers.get("Content-Length") is None:
            raise ApiError(411, "请求缺少 Content-Length")
        raw = self._read_body()
        if not raw:
            self._body_data = {}
            return self._body_data
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError(400, "请求不是合法的 JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "请求 JSON 必须是对象")
        self._body_data = data
        return data

    # ------------------------------------------------------------------ 方法分发
    def do_GET(self) -> None:  # noqa: N802
        self._safe(self._route_get)

    def do_HEAD(self) -> None:  # noqa: N802
        self._safe(self._route_head)

    def do_POST(self) -> None:  # noqa: N802
        self._safe(self._route_post)

    def do_PUT(self) -> None:  # noqa: N802
        self._safe(self._route_put)

    def do_DELETE(self) -> None:  # noqa: N802
        self._safe(self._route_delete)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, PUT, DELETE, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _safe(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except ApiError as exc:
            self._error(exc.status, exc.message, exc.fields)
        except BrokenPipeError:
            pass
        except Exception:  # noqa: BLE001 - 兜底，避免线程异常直接断开连接
            traceback.print_exc()
            try:
                self._error(500, "服务器内部错误，请查看服务日志")
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 路由
    def _path(self) -> str:
        return unquote(urlparse(self.path).path)

    def _route_get(self) -> None:
        path = self._path()
        if path == "/api/health":
            self._send_json({"ok": True, "app": calc.APP_ID, "version": __version__, "time": int(time.time())})
            return
        if path == "/api/meta":
            self._send_json(self.app.meta())
            return
        if path == "/api/items":
            query = parse_qs(urlparse(self.path).query)
            include_archived = str((query.get("archived") or ["0"])[-1]).lower() in ("1", "true", "yes")
            self._send_json(self.app.overview(include_archived=include_archived))
            return
        if path == "/api/settings":
            self._send_json({"settings": self.app.store.get_settings()})
            return
        if path == "/api/export":
            data = self.app.export_json()
            stamp = time.strftime("%Y%m%d-%H%M")
            body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
            self._send_bytes(
                body,
                200,
                "application/json; charset=utf-8",
                {
                    "Content-Disposition": 'attachment; filename="dailycost-%s.json"' % stamp,
                    "Cache-Control": "no-store",
                },
            )
            return
        if path == "/api/export.csv":
            body = self.app.export_csv().encode("utf-8")
            stamp = time.strftime("%Y%m%d-%H%M")
            self._send_bytes(
                body,
                200,
                "text/csv; charset=utf-8",
                {
                    "Content-Disposition": 'attachment; filename="dailycost-%s.csv"' % stamp,
                    "Cache-Control": "no-store",
                },
            )
            return
        match = re.fullmatch(r"/api/items/([A-Za-z0-9_\-]{1,64})", path)
        if match:
            self._send_json(self.app.detail(match.group(1)))
            return
        if path.startswith("/api/"):
            raise ApiError(404, "接口不存在")
        self._serve_static(path)

    def _route_head(self) -> None:
        path = self._path()
        if path.startswith("/api/"):
            self.send_response(405)
            self.send_header("Allow", "GET, POST, PUT, DELETE")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self._serve_static(path)

    def _route_post(self) -> None:
        # 先完整读掉请求体：即使某个接口不需要参数，也不能把 body 留在
        # keep-alive 连接里，否则下一个请求会以 "{}GET /api/..." 开头。
        self._body()
        path = self._path()
        if path == "/api/items":
            self._send_json(self.app.create(self._body()), 201)
            return
        if path == "/api/preview":
            self._send_json({"item": self.app.preview(self._body())})
            return
        if path == "/api/import":
            self._send_json(self.app.import_payload(self._body()))
            return
        if path == "/api/demo":
            count = self.app.store.seed_demo(self.app.today_fn())
            self._send_json({"ok": True, "seeded": count})
            return
        match = re.fullmatch(r"/api/items/([A-Za-z0-9_\-]{1,64})/archive", path)
        if match:
            body = self._body()
            archived = calc.to_bool(body.get("archived"), True)
            self._send_json({"item": self.app.set_archived(match.group(1), archived)})
            return
        if path == "/api/reset":
            body = self._body()
            if str(body.get("confirm") or "") != "RESET":
                raise ApiError(400, "请确认清空操作")
            self.app.store.reset()
            self._send_json({"ok": True})
            return
        if path.startswith("/api/"):
            raise ApiError(404, "接口不存在")
        raise ApiError(405, "不支持的方法")

    def _route_put(self) -> None:
        self._body()
        path = self._path()
        match = re.fullmatch(r"/api/items/([A-Za-z0-9_\-]{1,64})", path)
        if match:
            self._send_json({"item": self.app.update(match.group(1), self._body())})
            return
        if path == "/api/settings":
            try:
                settings = self.app.store.update_settings(self._body())
            except calc.ValidationError as exc:
                raise ApiError(422, exc.message, exc.fields)
            self._send_json({"settings": settings})
            return
        if path.startswith("/api/"):
            raise ApiError(404, "接口不存在")
        raise ApiError(405, "不支持的方法")

    def _route_delete(self) -> None:
        self._read_body()
        path = self._path()
        match = re.fullmatch(r"/api/items/([A-Za-z0-9_\-]{1,64})", path)
        if match:
            if not self.app.store.delete_item(match.group(1)):
                raise ApiError(404, "这件东西不存在，可能已经被删除了")
            self._send_json({"ok": True})
            return
        if path == "/api/demo":
            removed = self.app.store.remove_demo()
            self._send_json({"ok": True, "removed": removed})
            return
        if path.startswith("/api/"):
            raise ApiError(404, "接口不存在")
        raise ApiError(405, "不支持的方法")

    # ------------------------------------------------------------------ 静态资源
    def _serve_static(self, url_path: str) -> None:
        relative = url_path.lstrip("/")
        if relative in ("", "index.html"):
            file_path = STATIC_DIR / "index.html"
        else:
            candidate = (STATIC_DIR / relative).resolve()
            root = STATIC_DIR.resolve()
            if root != candidate and root not in candidate.parents:
                raise ApiError(404, "页面不存在")
            file_path = candidate
        if not file_path.is_file():
            raise ApiError(404, "页面不存在")
        try:
            stat = file_path.stat()
            etag = '"%x-%x"' % (int(stat.st_mtime), stat.st_size)
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = file_path.read_bytes()
        except OSError:
            raise ApiError(404, "页面不存在")
        suffix = file_path.suffix.lower()
        content_type = MIME_TYPES.get(suffix) or mimetypes.guess_type(str(file_path))[0] or "application/octet-stream"
        cache = "no-cache" if suffix in (".html", ".js", ".css") else "public, max-age=86400"
        self._send_bytes(body, 200, content_type, {"Cache-Control": cache, "ETag": etag})


def create_server(
    store,
    host: str = "0.0.0.0",
    port: int = 8897,
    today_fn: Optional[Callable[[], date]] = None,
) -> Tuple[ThreadingHTTPServer, App]:
    app = App(store, today_fn=today_fn)
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.daemon_threads = True
    return httpd, app


def port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        try:
            return sock.connect_ex((host if host not in ("", "0.0.0.0") else "127.0.0.1", port)) != 0
        except OSError:
            return False
