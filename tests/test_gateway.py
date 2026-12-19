"""统一网关 Unix Socket 入口的登录与业务流程回归测试。"""

import http.client
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.config import Config  # noqa: E402
from netmeter.store import Store  # noqa: E402
from netmeter.web import make_unix_server  # noqa: E402
from tests.helpers import StubSampler  # noqa: E402


class UnixHTTPConnection(http.client.HTTPConnection):
    """通过 AF_UNIX 套接字发送普通 HTTP/1.1 请求。"""

    def __init__(self, socket_path, timeout=10):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = str(socket_path)

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.socket_path)
        except Exception:
            sock.close()
            raise
        self.sock = sock


class GatewayUnixSocketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Config(Path(self.tmp.name))
        self.token = "gateway123"
        self.cfg.update({"token": self.token})
        self.store = Store(Path(self.tmp.name) / "netmeter.db")
        self.addCleanup(self.store.close)
        self.sampler = StubSampler(self.store)
        self.socket_path = Path(self.tmp.name) / "app.sock"
        self.httpd, self.app = make_unix_server(
            self.cfg, self.store, self.sampler, self.socket_path
        )
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}
        )
        self.thread.daemon = True
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    def request(self, method, path, payload=None, headers=None):
        headers = dict(headers or {})
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn = UnixHTTPConnection(self.socket_path)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        finally:
            conn.close()

    def login(self, token, path="/app/netmeter/api/login"):
        status, headers, raw = self.request(
            "POST", path, {"token": token}, headers={"Origin": "null"}
        )
        return status, headers, json.loads(raw.decode("utf-8"))

    def test_gateway_login_cookie_and_business_flow(self):
        # 修复前：成功分支读取 Unix Socket 的空 client_address[0]，触发 500。
        status, headers, body = self.login(self.token)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        cookie = headers.get("set-cookie", "")
        self.assertIn("netmeter_token=", cookie)
        cookie_pair = cookie.split(";", 1)[0]

        # 网关页面、静态资源与登录后的业务接口都经同一个 Unix Socket 工作。
        status, _, page = self.request("GET", "/app/netmeter")
        self.assertEqual(status, 200)
        self.assertIn(b'<base href="/app/netmeter/">', page)
        status, _, script = self.request("GET", "/app/netmeter/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn(b"NetMeter", script)

        status, _, raw = self.request(
            "GET", "/app/netmeter/api/status", headers={"Cookie": cookie_pair}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw.decode("utf-8"))["app"], "netmeter")

        status, _, raw = self.request(
            "GET", "/app/netmeter/api/session", headers={"Cookie": cookie_pair}
        )
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw.decode("utf-8"))["authenticated"])

        # 真实配置写入也必须在 Unix Socket 上成功，不能只通过登录接口。
        status, _, raw = self.request(
            "POST",
            "/app/netmeter/api/config",
            {"sample_interval": 7},
            headers={"Cookie": cookie_pair},
        )
        self.assertEqual(status, 200)
        saved = json.loads(raw.decode("utf-8"))
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["config"]["sample_interval"], 7)
        self.assertEqual(self.cfg.get("sample_interval"), 7)

    def test_failed_login_over_unix_returns_401_not_500(self):
        status, _, body = self.login("wrong-pass")
        self.assertEqual(status, 401, body)
        self.assertFalse(body["ok"])
        self.assertIn("访问令牌不正确", body["error"])

    def test_successful_login_clears_unix_rate_limit_bucket(self):
        for _ in range(4):
            status, _, _ = self.login("wrong-pass")
            self.assertEqual(status, 401)
        status, _, body = self.login(self.token)
        self.assertEqual(status, 200, body)
        # 如果成功分支没有清空与 _login_failed 相同的 "unix" 桶，
        # 下一次失败就会触发 429。
        for _ in range(4):
            status, _, _ = self.login("wrong-pass")
            self.assertEqual(status, 401)

    def test_unix_login_without_gateway_prefix(self):
        status, headers, body = self.login(self.token, path="/api/login")
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertIn("netmeter_token=", headers.get("set-cookie", ""))


if __name__ == "__main__":
    unittest.main()
