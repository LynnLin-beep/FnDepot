from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dailycost.store import Store  # noqa: E402
from dailycost.web import create_server  # noqa: E402

TODAY = date(2026, 12, 7)


def payload(**overrides):
    data = {
        "name": "机械键盘",
        "category": "digital",
        "purchase_date": "2026-01-01",
        "price": 699,
        "residual": 100,
        "life_value": 5,
        "life_unit": "year",
        "payback_mode": "usage",
        "other_daily_cost": 0.1,
        "electricity": {
            "enabled": True,
            "power_w": 2,
            "hours_per_day": 8,
            "days_per_week": 5,
            "standby_w": 0.1,
            "price": 0.56,
        },
    }
    data.update(overrides)
    return data


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.httpd, self.app = create_server(self.store, host="127.0.0.1", port=0, today_fn=lambda: TODAY)
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    # ------------------------------------------------------------------ helpers
    def request(self, method, path, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def json_request(self, method, path, body=None):
        status, headers, raw = self.request(method, path, body)
        return status, headers, json.loads(raw.decode("utf-8"))

    def create(self, **overrides):
        status, _, data = self.json_request("POST", "/api/items", payload(**overrides))
        self.assertEqual(status, 201, data)
        return data

    # ------------------------------------------------------------------ tests
    def test_health_and_meta(self):
        status, _, data = self.json_request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["app"], "dailycost")
        status, _, meta = self.json_request("GET", "/api/meta")
        self.assertEqual(status, 200)
        self.assertIn("categories", meta)
        self.assertEqual(meta["today"], TODAY.isoformat())
        self.assertEqual(len(meta["life_units"]), 3)
        self.assertEqual(meta["defaults"]["electricity_price"], 0.6)

    def test_empty_overview(self):
        status, _, data = self.json_request("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(data["items"], [])
        self.assertEqual(data["summary"]["count"], 0)
        self.assertEqual(data["summary"]["total_daily_cost"], 0.0)

    def test_create_and_list(self):
        item = self.create()
        self.assertEqual(item["name"], "机械键盘")
        self.assertTrue(item["id"])
        self.assertIn("calc", item)
        self.assertEqual(item["calc"]["days_owned"], 341)
        self.assertGreater(item["calc"]["daily_total_cost"], 0)

        status, _, data = self.json_request("GET", "/api/items")
        self.assertEqual(status, 200)
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["summary"]["count"], 1)
        self.assertEqual(data["summary"]["total_daily_cost"], item["calc"]["daily_total_cost"])

    def test_create_validation(self):
        status, _, data = self.json_request("POST", "/api/items", {"name": "", "price": -3})
        self.assertEqual(status, 422)
        self.assertIn("name", data["fields"])
        self.assertIn("price", data["fields"])
        self.assertIn("purchase_date", data["fields"])

    def test_detail_series(self):
        item = self.create()
        status, _, data = self.json_request("GET", "/api/items/" + item["id"])
        self.assertEqual(status, 200)
        self.assertEqual(data["item"]["id"], item["id"])
        self.assertGreater(len(data["series"]), 10)
        self.assertTrue(any(point["is_today"] for point in data["series"]))
        self.assertIn("average", data["series"][0])
        self.assertIn("planned", data["series"][0])

    def test_detail_not_found(self):
        status, _, data = self.json_request("GET", "/api/items/missing")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_update(self):
        item = self.create()
        status, _, data = self.json_request("PUT", "/api/items/" + item["id"], {"price": 899, "name": "新键盘"})
        self.assertEqual(status, 200)
        self.assertEqual(data["item"]["name"], "新键盘")
        self.assertEqual(data["item"]["price"], 899)

    def test_update_validation(self):
        item = self.create()
        status, _, data = self.json_request("PUT", "/api/items/" + item["id"], {"residual": 100000})
        self.assertEqual(status, 422)
        self.assertIn("residual", data["fields"])

    def test_archive(self):
        item = self.create()
        status, _, data = self.json_request("POST", "/api/items/%s/archive" % item["id"], {"archived": True})
        self.assertEqual(status, 200)
        self.assertTrue(data["item"]["archived"])
        self.assertEqual(data["item"]["calc"]["status"], "archived")
        status, _, listing = self.json_request("GET", "/api/items")
        self.assertEqual(listing["items"], [])
        status, _, archived_listing = self.json_request("GET", "/api/items?archived=1")
        self.assertEqual(len(archived_listing["items"]), 1)
        self.assertTrue(archived_listing["items"][0]["archived"])
        # 详情仍然可访问
        status, _, detail = self.json_request("GET", "/api/items/" + item["id"])
        self.assertEqual(status, 200)
        status, _, data = self.json_request("POST", "/api/items/%s/archive" % item["id"], {"archived": False})
        self.assertFalse(data["item"]["archived"])

    def test_delete(self):
        item = self.create()
        status, _, data = self.json_request("DELETE", "/api/items/" + item["id"])
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        status, _, _ = self.json_request("DELETE", "/api/items/" + item["id"])
        self.assertEqual(status, 404)

    def test_custom_tag_lifecycle(self):
        status, _, data = self.json_request("GET", "/api/settings")
        tags = data["settings"]["tags"]
        tags.append({"key": "tag-pet", "label": "宠物用品", "icon": "other", "children": []})
        status, _, data = self.json_request("PUT", "/api/settings", {"tags": tags})
        self.assertEqual(status, 200)
        self.assertEqual([t for t in data["settings"]["tags"] if t["key"] == "tag-pet"][0]["label"], "宠物用品")

        status, _, item = self.json_request(
            "POST",
            "/api/items",
            payload(name="猫粮", category="tag-pet", subcategory="猫粮", electricity={"enabled": False}),
        )
        self.assertEqual(status, 201)
        self.assertEqual(item["category_label"], "宠物用品")
        self.assertEqual(item["subcategory"], "猫粮")

        status, _, meta = self.json_request("GET", "/api/meta")
        pet = [tag for tag in meta["categories"] if tag["key"] == "tag-pet"][0]
        self.assertIn("猫粮", pet["children"])
        self.assertTrue(any("显卡" in tag.get("children", []) for tag in meta["categories"]))

        status, _, listing = self.json_request("GET", "/api/items")
        self.assertEqual(listing["summary"]["categories"][0]["label"], "宠物用品")

        status, _, raw = self.request("GET", "/api/export.csv")
        self.assertIn("宠物用品", raw.decode("utf-8"))

    def test_settings(self):
        status, _, data = self.json_request("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(data["settings"]["payback_mode"], "usage")
        status, _, data = self.json_request("PUT", "/api/settings", {"electricity_price": 0.52})
        self.assertEqual(status, 200)
        self.assertEqual(data["settings"]["electricity_price"], 0.52)
        status, _, data = self.json_request("PUT", "/api/settings", {"electricity_price": 999})
        self.assertEqual(status, 422)

    def test_preview_does_not_persist(self):
        status, _, data = self.json_request(
            "POST",
            "/api/preview",
            {"name": "临时", "purchase_date": "2026-01-01", "price": 365, "life_value": 1, "life_unit": "year"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(data["item"]["calc"]["daily_depreciation"], 1.0)
        status, _, listing = self.json_request("GET", "/api/items")
        self.assertEqual(listing["items"], [])

    def test_preview_invalid(self):
        status, _, data = self.json_request("POST", "/api/preview", {"name": "x"})
        self.assertEqual(status, 422)
        self.assertIn("purchase_date", data["fields"])

    def test_export_json(self):
        self.create()
        status, headers, raw = self.request("GET", "/api/export")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data["app"], "dailycost")
        self.assertEqual(len(data["items"]), 1)
        self.assertIn("settings", data)

    def test_export_csv(self):
        self.create()
        status, headers, raw = self.request("GET", "/api/export.csv")
        self.assertEqual(status, 200)
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("\ufeff"))
        self.assertIn("名称,一级标签,二级标签,购买日期", text)
        self.assertIn("机械键盘", text)

    def test_import(self):
        source = self.create(name="被导入的")
        exported = self.app.export_json()
        other = Store(Path(self.tmp.name) / "other.db")
        self.httpd2, _ = create_server(other, host="127.0.0.1", port=0, today_fn=lambda: TODAY)
        thread2 = threading.Thread(target=self.httpd2.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread2.start()
        base2 = "http://127.0.0.1:%d" % self.httpd2.server_address[1]
        try:
            request = urllib.request.Request(
                base2 + "/api/import",
                data=json.dumps({"mode": "replace", "data": exported}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                data = json.loads(response.read().decode("utf-8"))
            self.assertEqual(data["imported"], 1)
            self.assertEqual(other.get_item(source["id"])["name"], "被导入的")
        finally:
            self.httpd2.shutdown()
            self.httpd2.server_close()
            thread2.join(timeout=2)

    def test_demo_endpoints(self):
        status, _, data = self.json_request("POST", "/api/demo", {})
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["seeded"], 6)
        status, _, listing = self.json_request("GET", "/api/items")
        self.assertGreaterEqual(len(listing["items"]), 6)
        status, _, data = self.json_request("DELETE", "/api/demo")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(data["removed"], 6)
        status, _, listing = self.json_request("GET", "/api/items")
        self.assertEqual(listing["items"], [])

    def test_keepalive_after_bodyless_endpoint(self):
        """POST /api/demo 不读参数，也必须把 body 读掉，否则同连接的下一个请求会 501。"""
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        try:
            conn.request("POST", "/api/demo", body=b"{}", headers={"Content-Type": "application/json"})
            first = conn.getresponse()
            first.read()
            self.assertEqual(first.status, 200)
            conn.request("GET", "/api/items")
            second = conn.getresponse()
            payload = json.loads(second.read().decode("utf-8"))
            self.assertEqual(second.status, 200)
            self.assertGreaterEqual(len(payload["items"]), 6)
        finally:
            conn.close()

    def test_keepalive_reuses_connection_for_post_put_get(self):
        """同一连接上 POST → PUT → GET，body 必须按请求读取，不能串味。"""
        import http.client

        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        try:
            conn.request(
                "POST",
                "/api/items",
                body=json.dumps(payload(name="连接测试", price=500)).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            created = conn.getresponse()
            item = json.loads(created.read().decode("utf-8"))
            self.assertEqual(created.status, 201)
            conn.request(
                "PUT",
                "/api/items/" + item["id"],
                body=json.dumps({"price": 899}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            updated = conn.getresponse()
            body = json.loads(updated.read().decode("utf-8"))
            self.assertEqual(updated.status, 200)
            self.assertEqual(body["item"]["price"], 899)
            conn.request("GET", "/api/items")
            listing = conn.getresponse()
            data = json.loads(listing.read().decode("utf-8"))
            self.assertEqual(listing.status, 200)
            self.assertEqual(data["summary"]["total_invested"], 899.0)
        finally:
            conn.close()

    def test_reset_requires_confirmation(self):
        self.create()
        status, _, data = self.json_request("POST", "/api/reset", {})
        self.assertEqual(status, 400)
        status, _, data = self.json_request("POST", "/api/reset", {"confirm": "RESET"})
        self.assertEqual(status, 200)
        status, _, listing = self.json_request("GET", "/api/items")
        self.assertEqual(listing["items"], [])

    def test_static_index(self):
        status, headers, raw = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        text = raw.decode("utf-8")
        self.assertIn("日摊", text)
        self.assertIn("app.js", text)
        self.assertNotIn("http://", text.replace("http://www.w3.org", ""))

    def test_static_assets(self):
        for path, expected in (("/app.js", "javascript"), ("/style.css", "text/css"), ("/calc.js", "javascript")):
            status, headers, raw = self.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertIn(expected, headers["Content-Type"])
            self.assertGreater(len(raw), 100)

    def test_static_missing_and_traversal(self):
        status, _, _ = self.request("GET", "/nope.js")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/..%2f..%2fetc%2fpasswd")
        self.assertEqual(status, 404)

    def test_api_unknown(self):
        status, _, data = self.json_request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", data)

    def test_bad_json(self):
        request = urllib.request.Request(
            self.base + "/api/items",
            data=b"{not json",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

    def test_security_headers(self):
        status, headers, _ = self.request("GET", "/")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("Content-Security-Policy", headers)
        self.assertNotIn("X-Frame-Options", headers)  # fnOS 需要在 iframe 中打开

    def test_method_not_allowed(self):
        status, _, _ = self.request("PATCH", "/api/items")
        self.assertEqual(status, 501)


if __name__ == "__main__":
    unittest.main()
