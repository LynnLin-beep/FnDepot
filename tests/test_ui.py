import re
import sys
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

STATIC = Path(__file__).resolve().parent.parent / "src" / "netmeter" / "static"


class IdCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.tabs = []
        self.scripts = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if attrs.get("data-tab"):
            self.tabs.append(attrs["data-tab"])
        if tag == "script" and attrs.get("src"):
            self.scripts.append(attrs["src"])
        if tag == "link" and attrs.get("href"):
            self.links.append(attrs["href"])


class UiStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.js = (STATIC / "app.js").read_text(encoding="utf-8")
        cls.css = (STATIC / "style.css").read_text(encoding="utf-8")
        cls.parser = IdCollector()
        cls.parser.feed(cls.html)

    def test_assets_exist(self):
        for name in ("index.html", "app.js", "style.css", "icon_64.png"):
            self.assertTrue((STATIC / name).is_file(), name)
            self.assertGreater((STATIC / name).stat().st_size, 100, name)

    def test_unique_ids(self):
        ids = self.parser.ids
        duplicates = {i for i in ids if ids.count(i) > 1}
        self.assertFalse(duplicates, "重复 id: %s" % duplicates)

    def test_js_referenced_ids_exist(self):
        ids = set(self.parser.ids)
        referenced = set()
        for match in re.finditer(r"\$\(\s*[\"']#([A-Za-z0-9_-]+)", self.js):
            referenced.add(match.group(1))
        missing = sorted(referenced - ids)
        self.assertFalse(missing, "JS 引用了不存在的元素 id: %s" % missing)

    def test_tab_targets_exist(self):
        tabs = set()
        for match in re.finditer(r'data-tab="([a-z]+)"', self.html):
            tabs.add(match.group(1))
        for match in re.finditer(r'id="tab-([a-z]+)"', self.html):
            self.assertIn(match.group(1), tabs, "tab-panel 没有对应按钮")
        self.assertTrue(tabs)

    def test_scripts_and_styles_linked(self):
        self.assertTrue(any("app.js" in s for s in self.parser.scripts))
        self.assertTrue(any("style.css" in s for s in self.parser.links))

    def test_api_endpoints_known(self):
        known = {
            "/api/health",
            "/api/status",
            "/api/live",
            "/api/range",
            "/api/daily",
            "/api/monthly",
            "/api/risk",
            "/api/ports",
            "/api/services",
            "/api/port_series",
            "/api/config",
            "/api/export.csv",
            "/api/port_range",
            "/api/session",
            "/api/login",
            "/api/logout",
            "/api/password",
        }
        found = set(re.findall(r"`(/api/[a-z_.]+)|[\"'](/api/[a-z_.]+)", self.js))
        flat = {a or b for a, b in found}
        unknown = flat - known
        self.assertFalse(unknown, "JS 使用了未知接口: %s" % unknown)

    def test_services_tab_present(self):
        self.assertIn("services", self.parser.tabs)
        self.assertIn('id="tab-services"', self.html)
        self.assertIn("上传来源", self.html)
        self.assertIn("service-name", self.css)

    def test_css_has_core_tokens(self):
        for token in (".kpi", ".panel", ".tabs", ".gauge", ".data-table", "@media"):
            self.assertIn(token, self.css)

    def test_no_external_resources(self):
        # 离线可用：页面不应加载外部 CDN
        self.assertNotRegex(self.html, r"https?://")
        self.assertNotRegex(self.css, r"url\(\s*['\"]?https?://")


if __name__ == "__main__":
    unittest.main()
