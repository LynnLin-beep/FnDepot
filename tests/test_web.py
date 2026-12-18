import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter import __version__  # noqa: E402
from netmeter.config import Config  # noqa: E402
from netmeter.store import Store  # noqa: E402
from netmeter.web import make_server  # noqa: E402
from tests.helpers import StubSampler, seed_minutes  # noqa: E402


class WebApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.cfg = Config(Path(cls.tmp.name))
        cls.token = cls.cfg.get("token")
        cls.store = Store(Path(cls.tmp.name) / "netmeter.db")
        cls.seed_start, cls.seed_end = seed_minutes(cls.store, minutes=180)
        seed_minutes(cls.store, iface="eth1", minutes=60, tx_per_min=20 * 1024 * 1024)
        cls.sampler = StubSampler(cls.store)
        cls.httpd, cls.app = make_server(cls.cfg, cls.store, cls.sampler, "127.0.0.1", 0)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, kwargs={"poll_interval": 0.05})
        cls.thread.daemon = True
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=3)
        cls.store.close()
        cls.tmp.cleanup()

    def get(self, path, raw=False):
        req = urllib.request.Request(self.base + path, headers={"X-Auth-Token": self.token})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read()
            if raw:
                return resp.status, data, dict(resp.headers)
            return json.loads(data.decode("utf-8"))

    def post(self, path, payload):
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Auth-Token": self.token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_token_format(self):
        from netmeter.config import valid_access_token
        self.assertTrue(valid_access_token("abc123"))
        self.assertTrue(valid_access_token("A1b2c3d4"))
        self.assertFalse(valid_access_token("abcdef"))
        self.assertFalse(valid_access_token("123456"))
        self.assertFalse(valid_access_token("a1"))
        self.assertFalse(valid_access_token(""))

    def test_health(self):
        data = self.get("/api/health")
        self.assertTrue(data["ok"])
        self.assertEqual(data["version"], __version__)

    def test_status(self):
        data = self.get("/api/status")
        self.assertEqual(data["app"], "netmeter")
        self.assertEqual(data["iface"], "eth0")
        self.assertTrue(data["collecting"])
        names = [i["name"] for i in data["interfaces"]]
        self.assertIn("eth0", names)
        eth0 = [i for i in data["interfaces"] if i["name"] == "eth0"][0]
        self.assertEqual(eth0["rx_bps"], 1250000.0)
        self.assertIn("db", data)
        self.assertTrue(data["class_available"])

    def test_live(self):
        data = self.get("/api/live?iface=eth0")
        self.assertEqual(data["iface"], "eth0")
        self.assertEqual(len(data["series"]), 10)
        self.assertGreater(data["today"]["tx_bytes"], 0)
        self.assertGreaterEqual(data["conns"], 0)
        self.assertEqual(data["risk"]["level"], "watch")
        self.assertEqual(data["ports"][0]["port"], 51413)
        self.assertTrue(data["class"]["available"])
        self.assertEqual(data["class"]["rx_wan_bps"], 900000.0)
        self.assertGreater(data["today"]["tx_wan_bytes"], 0)
        self.assertGreater(data["today"]["tx_unclassified_bytes"], -1)

    def test_range(self):
        data = self.get("/api/range?iface=eth0&start=%d&end=%d" % (self.seed_start, self.seed_end))
        self.assertEqual(data["totals"]["tx_bytes"], 180 * 10 * 1024 * 1024)
        self.assertEqual(data["totals"]["rx_bytes"], 180 * 40 * 1024 * 1024)
        self.assertTrue(data["series"])
        self.assertIn("ports", data)
        totals = data["totals"]
        self.assertEqual(
            totals["tx_wan_bytes"] + totals["tx_lan_bytes"] + totals["tx_unclassified_bytes"],
            totals["tx_bytes"],
        )
        self.assertGreater(totals["tx_wan_bytes"], 0)
        point = data["series"][0]
        self.assertIn("tx_wan_bytes", point)

    def test_range_invalid(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/range?iface=eth0&start=200&end=100")
        self.assertEqual(ctx.exception.code, 400)

    def test_port_range_lookup(self):
        now = int(time.time())
        self.store.insert_ports(now, [
            {"port": 51413, "tx_bytes": 6000, "rx_bytes": 600, "tx_lan_bytes": 1000,
             "tx_wan_bytes": 5000, "rx_lan_bytes": 100, "rx_wan_bytes": 500,
             "conns": 4, "peers": 9},
        ])
        data = self.get(
            "/api/port_range?port=51413&start=%d&end=%d" % (now - 120, now + 120)
        )
        self.assertTrue(data["found"])
        self.assertEqual(data["tx_bytes"], 6000)
        self.assertIn("series", data)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/port_range?port=70000&start=%d&end=%d" % (now - 120, now + 120))
        self.assertEqual(ctx.exception.code, 400)

    def test_daily_and_monthly(self):
        daily = self.get("/api/daily?iface=eth0&days=7")
        self.assertTrue(daily["rows"])
        monthly = self.get("/api/monthly?iface=eth0&months=12")
        self.assertTrue(monthly["rows"])
        self.assertRegex(monthly["rows"][-1]["month"], r"^\d{4}-\d{2}$")
        row = monthly["rows"][-1]
        for key in ("tx_wan_bytes", "tx_lan_bytes", "tx_unclassified_bytes",
                    "rx_wan_bytes", "rx_lan_bytes", "rx_unclassified_bytes"):
            self.assertIn(key, row)
        self.assertGreater(row["tx_wan_bytes"], 0)
        self.assertGreater(row["tx_lan_bytes"], 0)
        self.assertEqual(
            row["tx_wan_bytes"] + row["tx_lan_bytes"] + row["tx_unclassified_bytes"],
            row["tx_bytes"],
        )

    def test_all_iface_queries(self):
        one = self.get("/api/range?iface=eth0&start=%d&end=%d" % (self.seed_start, self.seed_end))
        two = self.get("/api/range?iface=eth1&start=%d&end=%d" % (self.seed_start, self.seed_end))
        all_rows = self.get("/api/range?iface=all&start=%d&end=%d" % (self.seed_start, self.seed_end))
        self.assertEqual(all_rows["totals"]["tx_bytes"], one["totals"]["tx_bytes"] + two["totals"]["tx_bytes"])
        daily = self.get("/api/daily?iface=all&days=7")
        monthly = self.get("/api/monthly?iface=all&months=12")
        self.assertTrue(daily["rows"])
        self.assertTrue(monthly["rows"])

    def test_monthly_split_markup(self):
        status, page, _ = self.get("/", raw=True)
        self.assertEqual(status, 200)
        html = page.decode("utf-8")
        for element_id in ("yearTxSplit", "yearRxSplit", "monthAverageSplit", "monthMaxSplit"):
            self.assertIn('id="%s"' % element_id, html)
        self.assertIn("上传合计", html)
        status, script, _ = self.get("/static/app.js", raw=True)
        self.assertEqual(status, 200)
        js = script.decode("utf-8")
        self.assertIn("splitRowsText", js)
        self.assertIn("total-row", js)
        self.assertIn("全部物理网卡（总计）", js)
        self.assertIn("classNote", html)

    def test_risk(self):
        data = self.get("/api/risk?iface=eth0")
        self.assertEqual(data["score"], 42.0)
        self.assertEqual(data["level_label"], "需要关注")
        self.assertEqual(data["basis"]["mode"], "wan")
        self.assertIn("history", data)
        self.assertIn("events", data)
        self.assertIn("disclaimer", data)
        self.assertEqual(len(data["factors"]), 1)

    def test_ports_and_port_series(self):
        data = self.get("/api/ports?iface=eth0&window=3600")
        self.assertEqual(data["window"], 3600)
        self.assertIn("live", data)
        series = self.get("/api/port_series?port=51413&hours=6")
        self.assertEqual(series["port"], 51413)
        self.assertIn("series", series)

    def test_config_get_and_post(self):
        data = self.get("/api/config")
        self.assertIn("config", data)
        self.assertEqual(data["config"]["sample_interval"], 5)

        status, body = self.post("/api/config", {"sample_interval": 10, "ports_enabled": False})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["config"]["sample_interval"], 10)
        self.assertFalse(body["config"]["ports_enabled"])
        self.assertGreaterEqual(self.sampler.woken, 1)

        # 恢复默认
        self.post("/api/config", {"sample_interval": 5, "ports_enabled": True})

    def test_config_validation(self):
        for payload in (
            {"sample_interval": 0},
            {"sample_interval": 9999},
            {"port": 70000},
            {"risk": "bad"},
            {"unknown": 1},
        ):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.post("/api/config", payload)
            self.assertIn(ctx.exception.code, (400, 422), payload)

    def test_export_csv(self):
        status, body, headers = self.get(
            "/api/export.csv?iface=eth0&start=%d&end=%d&granularity=day" % (self.seed_start, self.seed_end),
            raw=True,
        )
        self.assertEqual(status, 200)
        text = body.decode("utf-8-sig")
        self.assertIn("day,iface,download_bytes,upload_bytes", text)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))

    def test_static(self):
        status, body, headers = self.get("/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn("流量哨兵".encode("utf-8"), body)
        self.assertIn(b"static/app.js", body)
        status, js, _ = self.get("/static/app.js", raw=True)
        self.assertIn(b"NetMeter", js)
        css_status, css, _ = self.get("/static/style.css", raw=True)
        self.assertEqual(css_status, 200)
        self.assertIn(b"--bg", css)

    def test_app_path_prefix(self):
        status, body, _ = self.get("/app/netmeter/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"static/app.js", body)
        self.assertIn(b'<base href="/app/netmeter/">', body)
        status, js, _ = self.get("/app/netmeter/static/app.js", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b"NetMeter", js)
        data = self.get("/app/netmeter/api/status")
        self.assertEqual(data["app"], "netmeter")

    def test_gateway_entry_without_trailing_slash_serves_page_directly(self):
        # 手机 App / 网关直接打开 /app/netmeter 时不能依赖 302；页面必须
        # 直接返回并用 /app/netmeter/ 作为 base，否则 static/app.js 解析错位，
        # 界面会永久停在“连接中…”。
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                raise AssertionError("unexpected redirect %s" % code)

        opener = urllib.request.build_opener(NoRedirect)
        req = urllib.request.Request(self.base + "/app/netmeter")
        with opener.open(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            body = resp.read()
        self.assertIn(b'<base href="/app/netmeter/">', body)
        self.assertIn(b"static/app.js", body)
        # 根路径也带 base，直接 HTTP 访问不受影响
        status, body, _ = self.get("/", raw=True)
        self.assertEqual(status, 200)
        self.assertIn(b'<base href="/">', body)

    def test_services_api(self):
        now = int(time.time())
        self.store.insert_services(now, "eth0", [
            {
                "service_key": "cg:0:/system.slice/demo.service",
                "label": "demo",
                "uid": 0,
                "user": "",
                "cgroup": "/system.slice/demo.service",
                "process": "demo",
                "pids": [100],
                "ports": [51413],
                "tx_bytes": 6000,
                "rx_bytes": 600,
                "tx_lan_bytes": 5000,
                "tx_wan_bytes": 1000,
                "rx_lan_bytes": 500,
                "rx_wan_bytes": 100,
                "conns": 3,
            }
        ])
        data = self.get("/api/services?iface=eth0&window=3600")
        self.assertEqual(data["iface"], "eth0")
        self.assertTrue(data["owner_supported"])
        self.assertEqual(data["live"][0]["label"], "demo")
        self.assertGreater(data["live_tx_bps"], 0)
        self.assertGreater(data["iface_tx_bps"], 0)
        self.assertIsNotNone(data["live_coverage"])
        self.assertTrue(data["range"])
        self.assertEqual(data["range"][0]["label"], "demo")
        self.assertGreater(data["range_attributed_tx_bytes"], 0)
        self.assertGreater(data["range_total_tx_bytes"], 0)
        self.assertIsNotNone(data["range_coverage"])
        self.assertNotIn("token", data)
        # 鉴权仍然生效
        req = urllib.request.Request(self.base + "/app/netmeter/api/services")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 401)

    def test_static_traversal(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/static/../netmeter/web.py")
        self.assertEqual(ctx.exception.code, 404)

    def test_session_and_login(self):
        with urllib.request.urlopen(self.base + "/api/session", timeout=10) as resp:
            anon = json.loads(resp.read().decode("utf-8"))
        self.assertFalse(anon["authenticated"])
        self.assertTrue(anon["token_required"])
        req = urllib.request.Request(
            self.base + "/api/login",
            data=json.dumps({"token": self.token}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            cookie = resp.headers.get("Set-Cookie", "")
            resp.read()
        self.assertIn("netmeter_token=", cookie)
        req = urllib.request.Request(
            self.base + "/api/status",
            headers={"Cookie": cookie.split(";", 1)[0]},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["app"], "netmeter")

    def test_mobile_null_origin_login_and_cross_site_block(self):
        # 手机端 WebView 常见 Origin: null，不能误判为跨站
        req = urllib.request.Request(
            self.base + "/api/login",
            data=json.dumps({"token": self.token}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": "null"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            resp.read()
        # 明确的浏览器跨站请求仍然拒绝
        req = urllib.request.Request(
            self.base + "/api/config",
            data=json.dumps({"sample_interval": 5}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Auth-Token": self.token,
                "Sec-Fetch-Site": "cross-site",
            },
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 403)

    def test_change_password(self):
        old = self.token
        new = "newpass123"

        def change(token, current, candidate, confirm=None):
            req = urllib.request.Request(
                self.base + "/api/password",
                data=json.dumps({"current": current, "new": candidate}).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "X-Auth-Token": token,
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))

        # 当前密码错误 / 新密码太弱
        for payload in (("wrong", new), (old, "abcdef"), (old, "123456")):
            req = urllib.request.Request(
                self.base + "/api/password",
                data=json.dumps({"current": payload[0], "new": payload[1]}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Auth-Token": old},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertIn(ctx.exception.code, (400, 403))

        status, body = change(old, old, new)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.__class__.token = new
        try:
            self.assertEqual(self.get("/api/status")["app"], "netmeter")
            req = urllib.request.Request(self.base + "/api/status", headers={"X-Auth-Token": old})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 401)
        finally:
            change(new, new, old)
            self.__class__.token = old

    def test_token_protection(self):
        self.cfg.update({"token": "s3cret7"})
        try:
            req = urllib.request.Request(self.base + "/api/status")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(ctx.exception.code, 401)
            data = self.get("/api/status?token=s3cret7")
            self.assertEqual(data["app"], "netmeter")
            # 页面带 token 访问后会下发 Cookie，后续 API 用 Cookie 鉴权
            req = urllib.request.Request(self.base + "/?token=s3cret7")
            with urllib.request.urlopen(req, timeout=10) as resp:
                cookie = resp.headers.get("Set-Cookie", "")
                resp.read()
            self.assertIn("netmeter_token=s3cret7", cookie)
            req = urllib.request.Request(
                self.base + "/api/status",
                headers={"Cookie": "netmeter_token=s3cret7"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                self.assertEqual(json.loads(resp.read().decode("utf-8"))["app"], "netmeter")
            # 错误的 Cookie 仍然拒绝
            req = urllib.request.Request(
                self.base + "/api/status",
                headers={"Cookie": "netmeter_token=wrong"},
            )
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(req, timeout=10)
            # 健康检查不需要令牌
            self.assertTrue(self.get("/api/health")["ok"])
        finally:
            self.cfg.update({"token": self.token})

    def test_unknown_api(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/nope")
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
