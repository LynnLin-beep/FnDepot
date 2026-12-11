from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dailycost import calc  # noqa: E402
from dailycost.store import Store  # noqa: E402

TODAY = date(2026, 12, 7)


def payload(**overrides):
    data = {
        "name": "电热水壶",
        "category": "kitchen",
        "purchase_date": "2026-06-01",
        "price": 259,
        "residual": 20,
        "life_value": 4,
        "life_unit": "year",
        "payback_mode": "usage",
        "alt_daily_cost": 0,
        "other_daily_cost": 0.05,
        "electricity": {
            "enabled": True,
            "power_w": 1800,
            "hours_per_day": 0.2,
            "days_per_week": 7,
            "standby_w": 0,
            "price": 0.6,
        },
        "note": "每天烧两壶水",
    }
    data.update(overrides)
    return data


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "sub" / "dailycost.db"
        self.store = Store(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_create_and_read(self):
        item = self.store.create_item(payload())
        self.assertTrue(item["id"])
        self.assertEqual(item["name"], "电热水壶")
        self.assertTrue(item["electricity"]["enabled"])
        self.assertEqual(item["electricity"]["power_w"], 1800)
        self.assertFalse(item["archived"])
        self.assertEqual(self.store.count(), 1)
        fetched = self.store.get_item(item["id"])
        self.assertEqual(fetched["name"], "电热水壶")
        self.assertEqual(fetched["electricity"]["price"], 0.6)

    def test_persists_across_reopen(self):
        item = self.store.create_item(payload())
        reopened = Store(self.db)
        self.assertEqual(reopened.get_item(item["id"])["price"], 259)

    def test_update_merges_and_revalidates(self):
        item = self.store.create_item(payload())
        updated = self.store.update_item(item["id"], {"price": 399, "electricity": {"power_w": 2000}})
        self.assertEqual(updated["price"], 399)
        self.assertEqual(updated["electricity"]["power_w"], 2000)
        self.assertEqual(updated["electricity"]["hours_per_day"], 0.2)
        self.assertEqual(updated["created_at"], item["created_at"])

    def test_update_rejects_invalid(self):
        item = self.store.create_item(payload())
        with self.assertRaises(calc.ValidationError):
            self.store.update_item(item["id"], {"residual": 9999})

    def test_update_missing_returns_none(self):
        self.assertIsNone(self.store.update_item("nope", {"name": "x"}))

    def test_delete(self):
        item = self.store.create_item(payload())
        self.assertTrue(self.store.delete_item(item["id"]))
        self.assertFalse(self.store.delete_item(item["id"]))
        self.assertIsNone(self.store.get_item(item["id"]))

    def test_archive_filters_list(self):
        a = self.store.create_item(payload(name="A"))
        self.store.create_item(payload(name="B"))
        self.store.set_archived(a["id"], True)
        self.assertEqual([it["name"] for it in self.store.list_items()], ["B"])
        self.assertEqual(len(self.store.list_items(include_archived=True)), 2)

    def test_settings_roundtrip(self):
        defaults = self.store.get_settings()
        self.assertEqual(defaults["electricity_price"], 0.6)
        self.assertEqual(defaults["payback_mode"], "usage")
        changed = self.store.update_settings({"electricity_price": 0.55, "payback_mode": "saving"})
        self.assertEqual(changed["electricity_price"], 0.55)
        self.assertEqual(self.store.get_settings()["payback_mode"], "saving")

    def test_settings_validation(self):
        with self.assertRaises(calc.ValidationError):
            self.store.update_settings({"electricity_price": -1})
        with self.assertRaises(calc.ValidationError):
            self.store.update_settings({"payback_mode": "magic"})

    def test_export_import_roundtrip(self):
        a = self.store.create_item(payload(name="A", id="fixed-id-1"))
        self.store.create_item(payload(name="B"))
        data = self.store.export_data()
        self.assertEqual(len(data["items"]), 2)
        self.assertEqual(data["app"], "dailycost")

        other = Store(Path(self.tmp.name) / "other.db")
        result = other.import_data(data)
        self.assertEqual(result["imported"], 2)
        self.assertEqual(other.get_item(a["id"])["name"], "A")
        self.assertEqual(other.count(), 2)

    def test_import_replace(self):
        self.store.create_item(payload(name="old"))
        other = Store(Path(self.tmp.name) / "other2.db")
        other.create_item(payload(name="will-be-removed"))
        other.import_data(self.store.export_data(), mode="replace")
        self.assertEqual(other.count(), 1)
        self.assertEqual(other.list_items()[0]["name"], "old")

    def test_import_rejects_bad_items_with_details(self):
        data = {"items": [payload(name="ok", price=1), payload(name="bad", price=-5)]}
        with self.assertRaises(calc.ValidationError) as ctx:
            self.store.import_data(data)
        self.assertIn("bad", ctx.exception.fields)

    def test_import_rejects_non_list(self):
        with self.assertRaises(calc.ValidationError):
            self.store.import_data({"items": "nope"})

    def test_demo_seed_and_remove(self):
        count = self.store.seed_demo(TODAY)
        self.assertGreaterEqual(count, 6)
        self.assertEqual(self.store.count(), count)
        self.assertTrue(all(item["is_demo"] for item in self.store.list_items()))
        again = self.store.seed_demo(TODAY)
        self.assertEqual(again, count)
        self.assertEqual(self.store.count(), count)
        removed = self.store.remove_demo()
        self.assertEqual(removed, count)
        self.assertEqual(self.store.count(), 0)

    def test_reset(self):
        self.store.create_item(payload())
        self.store.update_settings({"electricity_price": 0.7})
        self.store.reset()
        self.assertEqual(self.store.count(), 0)
        self.assertEqual(self.store.get_settings()["electricity_price"], 0.6)

    def test_unicode_and_note(self):
        item = self.store.create_item(payload(name="空气炸锅 · 5.5L", note="偶尔用，周末炸薯条 🍟"))
        self.assertIn("🍟", item["note"])
        self.assertEqual(item["name"], "空气炸锅 · 5.5L")

    def test_computed_after_fetch(self):
        item = self.store.create_item(payload())
        computed = calc.compute_item(item, today=TODAY)
        self.assertAlmostEqual(computed["calc"]["daily_kwh"], 1800 * 0.2 / 1000)
        self.assertEqual(computed["calc"]["status"], "active")

    def test_migrates_v1_database(self):
        legacy = Path(self.tmp.name) / "legacy.db"
        conn = sqlite3.connect(str(legacy))
        try:
            conn.executescript(
                """
                CREATE TABLE items (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'other',
                    purchase_date TEXT NOT NULL, price REAL NOT NULL DEFAULT 0, residual REAL NOT NULL DEFAULT 0,
                    life_value REAL NOT NULL DEFAULT 1, life_unit TEXT NOT NULL DEFAULT 'day',
                    payback_mode TEXT NOT NULL DEFAULT 'usage', alt_daily_cost REAL NOT NULL DEFAULT 0,
                    other_daily_cost REAL NOT NULL DEFAULT 0, electricity_enabled INTEGER NOT NULL DEFAULT 0,
                    power_w REAL NOT NULL DEFAULT 0, hours_per_day REAL NOT NULL DEFAULT 0,
                    days_per_week REAL NOT NULL DEFAULT 7, standby_w REAL NOT NULL DEFAULT 0,
                    electricity_price REAL, note TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
                    is_demo INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
                );
                CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                PRAGMA user_version = 1;
                INSERT INTO items (id, name, category, purchase_date, price, life_value, life_unit, created_at, updated_at)
                VALUES ('legacy-id', '旧物品', 'digital', '2025-01-01', 100, 1, 'year', 1, 1);
                """
            )
            conn.commit()
        finally:
            conn.close()
        migrated = Store(legacy)
        item = migrated.get_item("legacy-id")
        self.assertEqual(item["subcategory"], "")
        self.assertIsNone(item["electricity"]["start_time"])
        self.assertEqual(migrated.get_settings()["tariff"]["enabled"], False)
        check = sqlite3.connect(str(legacy))
        try:
            self.assertEqual(check.execute("PRAGMA user_version").fetchone()[0], 2)
        finally:
            check.close()

    def test_custom_primary_tag(self):
        tags = self.store.get_settings()["tags"]
        tags.append({"key": "tag-pet", "label": "宠物用品", "icon": "other", "children": ["猫粮"]})
        self.store.update_settings({"tags": tags})
        item = self.store.create_item(payload(name="猫粮", category="tag-pet", subcategory="猫粮"))
        self.assertEqual(item["category"], "tag-pet")
        self.assertEqual(calc.category_label(item["category"], self.store.get_settings()), "宠物用品")

    def test_new_subcategory_auto_registers(self):
        self.store.create_item(payload(name="水冷散热器", category="digital", subcategory="水冷"))
        digital = [tag for tag in self.store.get_settings()["tags"] if tag["key"] == "digital"][0]
        self.assertIn("水冷", digital["children"])
        # 再创建一次不应重复
        self.store.create_item(payload(name="水冷头", category="digital", subcategory="水冷"))
        digital = [tag for tag in self.store.get_settings()["tags"] if tag["key"] == "digital"][0]
        self.assertEqual(digital["children"].count("水冷"), 1)

    def test_update_registers_new_subcategory(self):
        item = self.store.create_item(payload(category="digital", subcategory="显卡"))
        self.store.update_item(item["id"], {"subcategory": "声卡"})
        digital = [tag for tag in self.store.get_settings()["tags"] if tag["key"] == "digital"][0]
        self.assertIn("声卡", digital["children"])

    def test_tariff_settings_roundtrip(self):
        tariff = {
            "enabled": True,
            "segments": [
                {"label": "谷", "start": "00:00", "end": "08:00", "price": 0.3},
                {"label": "峰", "start": "08:00", "end": "24:00", "price": 1.2},
            ],
        }
        settings = self.store.update_settings({"tariff": tariff})
        self.assertTrue(settings["tariff"]["enabled"])
        self.assertEqual(settings["tariff"]["segments"][1]["price"], 1.2)
        self.assertEqual(self.store.get_settings()["tariff"]["segments"][0]["label"], "谷")

    def test_tariff_settings_validation(self):
        with self.assertRaises(calc.ValidationError):
            self.store.update_settings(
                {"tariff": {"enabled": True, "segments": [{"label": "峰", "start": "08:00", "end": "20:00", "price": 1}]}}
            )

    def test_schema_version(self):
        conn = sqlite3.connect(str(self.db))
        try:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 2)
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
        self.assertIn("items", tables)
        self.assertIn("settings", tables)


if __name__ == "__main__":
    unittest.main()
