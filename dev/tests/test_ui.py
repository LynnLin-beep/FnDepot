from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

STATIC = ROOT / "src" / "dailycost" / "static"


class UiTests(unittest.TestCase):
    def read(self, name: str) -> str:
        return (STATIC / name).read_text(encoding="utf-8")

    def test_index_has_core_structure(self):
        html = self.read("index.html")
        self.assertIn('lang="zh-CN"', html)
        self.assertIn('id="main"', html)
        self.assertIn('id="theme-toggle"', html)
        self.assertIn('id="toast-region"', html)
        self.assertIn('class="tabbar"', html)
        self.assertIn('href="#/new"', html)
        self.assertIn('src="app.js"', html)
        self.assertIn('src="calc.js"', html)
        self.assertIn('href="style.css"', html)
        self.assertIn("viewport", html)
        self.assertIn('rel="icon"', html)

    def test_no_external_resources(self):
        for name in ("index.html", "style.css", "app.js", "calc.js"):
            text = self.read(name)
            urls = re.findall(r"https?://[^\s\"'<>)]+", text)
            # 允许 XML 命名空间与 CSS 内联 SVG 的命名空间
            urls = [u for u in urls if "www.w3.org" not in u]
            self.assertEqual(urls, [], "%s 含外部资源：%s" % (name, urls))

    def test_css_tokens_and_dark_theme(self):
        css = self.read("style.css")
        for token in ("--bg", "--ink", "--accent", "--surface", "--radius", "--serif"):
            self.assertIn(token, css)
        self.assertIn('html[data-theme="dark"]', css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", css)
        self.assertIn("@media (max-width: 760px)", css)
        self.assertIn(".list-name > svg", css)

    def test_app_has_views_and_actions(self):
        js = self.read("app.js")
        for name in (
            "renderOverview",
            "renderItems",
            "renderDetail",
            "renderForm",
            "renderSettings",
            "renderAbout",
            "saveItem",
            "confirmDialog",
            "chartMarkup",
        ):
            self.assertIn("function " + name, js)
        for route in ('"overview"', '"items"', '"detail"', '"form"', '"settings"', '"about"'):
            self.assertIn(route, js)
        self.assertIn("DailyCostCalc", js)

    def test_calc_mirror_exports(self):
        js = self.read("calc.js")
        for name in ("computeItem", "summarize", "lifeToDays", "DEFAULT_TARIFF_SEGMENTS"):
            self.assertIn(name + ":", js)
        self.assertIn("MONTH_DAYS", js)
        self.assertIn("payback_mode", js)

    def test_form_has_all_fields(self):
        js = self.read("app.js")
        for field in (
            "f-name",
            "f-purchase",
            "f-price",
            "f-residual",
            "f-life",
            "f-life-unit",
            "f-other",
            "f-elec",
            "f-power",
            "f-hours",
            "f-days",
            "f-standby",
            "f-elec-price",
            "f-alt",
            "f-subcat",
            "f-elec-start",
            "f-note",
        ):
            self.assertIn(field, js)

    def test_custom_date_picker(self):
        js = self.read("app.js")
        self.assertNotIn('type="date"', js)
        for token in ("subcat-options", "tag-option", "chooseSubcategory", "positionTagOptions"):
            self.assertIn(token, js)
        self.assertNotIn("<datalist", js)
        for token in ("date-popover", "f-purchase-trigger", "openDatePicker", "renderDatePopover", "date-day"):
            self.assertIn(token, js)
        css = self.read("style.css")
        for token in (".date-popover", ".date-grid", ".date-day.is-selected"):
            self.assertIn(token, css)

    def test_tag_manager_ui(self):
        js = self.read("app.js")
        for token in ("tag-manager", "data-tag-add-primary", "data-tag-add-child", "readTagManager", "tagManagerHtml"):
            self.assertIn(token, js)
        self.assertIn("children", js)

    def test_accessibility_basics(self):
        html = self.read("index.html")
        self.assertIn('aria-label="主导航"', html)
        self.assertIn('aria-live="polite"', html)
        js = self.read("app.js")
        self.assertIn("aria-label", js)
        self.assertIn("document.addEventListener(\"keydown\"", js)

    def test_theme_persistence(self):
        js = self.read("app.js")
        self.assertIn("dailycost.theme", js)
        self.assertIn("prefers-color-scheme", js)

    def test_manifest_shape(self):
        manifest = json.loads((ROOT / "fnpack" / "app" / "ui" / "config").read_text(encoding="utf-8"))
        entry = manifest[".url"]["dailycost.main"]
        self.assertEqual(entry["icon"], "images/icon_{0}.png")
        self.assertEqual(entry["url"], "/")


if __name__ == "__main__":
    unittest.main()
