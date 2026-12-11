from __future__ import annotations

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dailycost import calc  # noqa: E402


TODAY = date(2026, 12, 7)


def make(**overrides):
    payload = {
        "name": "测试物品",
        "category": "digital",
        "purchase_date": (TODAY - timedelta(days=99)).isoformat(),
        "price": 3650,
        "residual": 0,
        "life_value": 365,
        "life_unit": "day",
        "payback_mode": "usage",
    }
    payload.update(overrides)
    return calc.compute_item(calc.normalize_item(payload), today=TODAY)


class BasicUsageTests(unittest.TestCase):
    def test_one_year_of_days(self):
        item = make()
        c = item["calc"]
        self.assertEqual(c["days_owned"], 100)
        self.assertEqual(c["days_expected"], 365)
        self.assertEqual(c["days_remaining"], 265)
        self.assertAlmostEqual(c["daily_depreciation"], 10.0)
        self.assertAlmostEqual(c["accrued_depreciation"], 1000.0)
        self.assertAlmostEqual(c["book_value"], 2650.0)
        self.assertAlmostEqual(c["daily_total_cost"], 10.0)
        self.assertAlmostEqual(c["monthly_total_cost"], 304.38)
        self.assertEqual(c["status"], "active")
        self.assertEqual(c["payback_date"], (TODAY + timedelta(days=265)).isoformat())
        self.assertAlmostEqual(c["payback_ratio"], 0.274)

    def test_purchase_today_counts_as_first_day(self):
        item = make(purchase_date=TODAY.isoformat())
        c = item["calc"]
        self.assertEqual(c["days_owned"], 1)
        self.assertAlmostEqual(c["accrued_depreciation"], 10.0)
        self.assertFalse(c["upcoming"])

    def test_future_purchase_has_no_cost_yet(self):
        item = make(purchase_date=(TODAY + timedelta(days=10)).isoformat(), price=1200, life_value=120)
        c = item["calc"]
        self.assertEqual(c["days_owned"], 0)
        self.assertTrue(c["upcoming"])
        self.assertEqual(c["status"], "upcoming")
        self.assertEqual(c["accrued_depreciation"], 0.0)
        self.assertEqual(c["book_value"], 1200.0)
        self.assertEqual(c["days_remaining"], 120)

    def test_fully_depreciated_and_overdue(self):
        item = make(purchase_date=(TODAY - timedelta(days=399)).isoformat(), price=1000, life_value=100, life_unit="day")
        c = item["calc"]
        self.assertEqual(c["days_owned"], 400)
        self.assertEqual(c["days_expected"], 100)
        self.assertEqual(c["days_overdue"], 300)
        self.assertEqual(c["paid_back_amount"], 1000.0)
        self.assertEqual(c["payback_ratio"], 1.0)
        self.assertEqual(c["book_value"], 0.0)
        self.assertEqual(c["status"], "paid_off")
        self.assertAlmostEqual(c["daily_total_cost"], 10.0)
        self.assertAlmostEqual(c["accrued_total_cost"], 1000.0)

    def test_residual_value(self):
        item = make(price=1000, residual=400, life_value=100, purchase_date=(TODAY - timedelta(days=49)).isoformat())
        c = item["calc"]
        self.assertAlmostEqual(c["depreciable"], 600)
        self.assertAlmostEqual(c["daily_depreciation"], 6)
        self.assertAlmostEqual(c["accrued_depreciation"], 300)
        self.assertAlmostEqual(c["book_value"], 700)
        self.assertAlmostEqual(c["depreciation_ratio"], 0.5)

    def test_zero_price_is_immediately_paid_off(self):
        item = make(price=0, residual=0, life_value=30)
        c = item["calc"]
        self.assertEqual(c["payback_ratio"], 1.0)
        self.assertEqual(c["payback_date"], item["calc"]["purchase_date"])
        self.assertEqual(c["daily_total_cost"], 0.0)

    def test_percentages_are_capped(self):
        item = make(purchase_date=(TODAY - timedelta(days=2000)).isoformat(), life_value=1, life_unit="year")
        c = item["calc"]
        self.assertEqual(c["payback_ratio"], 1.0)
        self.assertGreater(c["usage_ratio"], 1.0)


class LifeSpanTests(unittest.TestCase):
    def test_month_arithmetic_handles_month_end(self):
        item = make(purchase_date="2026-01-31", life_value=1, life_unit="month")
        self.assertEqual(item["calc"]["days_expected"], 28)
        self.assertEqual(item["calc"]["end_date"], "2026-02-27")

    def test_year_arithmetic_handles_leap_day(self):
        item = make(purchase_date="2024-02-29", life_value=1, life_unit="year")
        self.assertEqual(item["calc"]["days_expected"], 365)

    def test_year_arithmetic_normal(self):
        item = make(purchase_date="2023-03-01", life_value=1, life_unit="year")
        self.assertEqual(item["calc"]["days_expected"], 366)

    def test_fractional_years(self):
        item = make(purchase_date="2026-01-01", life_value=1.5, life_unit="year")
        self.assertEqual(item["calc"]["days_expected"], 546)

    def test_days_are_rounded(self):
        item = make(life_value=2.5, life_unit="year")
        self.assertGreater(item["calc"]["days_expected"], 900)


class ElectricityTests(unittest.TestCase):
    def test_daily_energy_and_cost(self):
        item = make(
            price=1000,
            life_value=10,
            life_unit="year",
            electricity={
                "enabled": True,
                "power_w": 1000,
                "hours_per_day": 1,
                "days_per_week": 7,
                "standby_w": 0,
                "price": 0.5,
            },
        )
        c = item["calc"]
        self.assertAlmostEqual(c["daily_kwh"], 1.0)
        self.assertAlmostEqual(c["daily_electricity_cost"], 0.5)
        self.assertAlmostEqual(c["monthly_kwh"], 30.44)
        self.assertAlmostEqual(c["yearly_electricity_cost"], 182.5)
        self.assertAlmostEqual(c["daily_total_cost"], round(1000 / c["days_expected"], 2) + 0.5, places=2)

    def test_weekly_schedule_and_standby(self):
        item = make(
            price=1000,
            electricity={
                "enabled": True,
                "power_w": 780,
                "hours_per_day": 6,
                "days_per_week": 5,
                "standby_w": 1.5,
                "price": 0.56,
            },
        )
        c = item["calc"]
        expected_kwh = (780 * 30 + 1.5 * 138) / 1000 / 7
        self.assertAlmostEqual(c["daily_kwh"], round(expected_kwh, 4))
        self.assertAlmostEqual(c["daily_electricity_cost"], round(expected_kwh * 0.56, 2))

    def test_disabled_electricity_is_zero(self):
        item = make(electricity={"enabled": False, "power_w": 2000, "hours_per_day": 8, "days_per_week": 7})
        c = item["calc"]
        self.assertEqual(c["daily_kwh"], 0.0)
        self.assertEqual(c["daily_electricity_cost"], 0.0)

    def test_settings_default_price(self):
        item = make(
            electricity={"enabled": True, "power_w": 1000, "hours_per_day": 1, "days_per_week": 7, "standby_w": 0},
        )
        c = item["calc"]
        self.assertAlmostEqual(c["electricity_price"], 0.6)
        self.assertAlmostEqual(c["daily_electricity_cost"], 0.6)

        custom = calc.compute_item(
            calc.normalize_item(
                {
                    "name": "x",
                    "purchase_date": "2026-01-01",
                    "price": 10,
                    "life_value": 1,
                    "life_unit": "year",
                    "electricity": {"enabled": True, "power_w": 1000, "hours_per_day": 1, "days_per_week": 7},
                }
            ),
            today=TODAY,
            settings={"electricity_price": 0.28},
        )
        self.assertAlmostEqual(custom["calc"]["daily_electricity_cost"], 0.28)

    def test_running_cost_adds_to_daily_total(self):
        item = make(
            price=365,
            life_value=365,
            other_daily_cost=1.25,
            electricity={"enabled": True, "power_w": 1000, "hours_per_day": 1, "days_per_week": 7, "standby_w": 0},
        )
        c = item["calc"]
        self.assertAlmostEqual(c["daily_depreciation"], 1.0)
        self.assertAlmostEqual(c["daily_running_cost"], 1.85)
        self.assertAlmostEqual(c["daily_total_cost"], 2.85)
        self.assertAlmostEqual(c["lifetime_total_cost"], 365 + 1.85 * 365)


class TariffTests(unittest.TestCase):
    TARIFF = {
        "enabled": True,
        "segments": [
            {"label": "谷", "start": "00:00", "end": "08:00", "price": 0.30},
            {"label": "峰", "start": "08:00", "end": "12:00", "price": 1.00},
            {"label": "平", "start": "12:00", "end": "17:00", "price": 0.65},
            {"label": "峰", "start": "17:00", "end": "21:00", "price": 1.00},
            {"label": "平", "start": "21:00", "end": "24:00", "price": 0.65},
        ],
    }

    def settings(self):
        return {"electricity_price": 0.6, "tariff": self.TARIFF}

    def electric(self, **overrides):
        payload = {
            "name": "峰谷测试",
            "purchase_date": "2026-01-01",
            "price": 1000,
            "life_value": 10,
            "life_unit": "year",
            "electricity": {
                "enabled": True,
                "power_w": 1000,
                "hours_per_day": 4,
                "days_per_week": 7,
                "standby_w": 0,
                "start_time": "19:00",
            },
        }
        payload.update(overrides)
        return calc.compute_item(calc.normalize_item(payload), today=TODAY, settings=self.settings())

    def test_all_valley_window(self):
        item = self.electric(
            electricity={"enabled": True, "power_w": 1000, "hours_per_day": 8, "days_per_week": 7, "standby_w": 0, "start_time": "00:00"}
        )
        c = item["calc"]
        self.assertEqual(c["tariff_mode"], "tou-window")
        self.assertAlmostEqual(c["daily_kwh"], 8.0)
        self.assertAlmostEqual(c["daily_electricity_cost"], 2.4)
        self.assertAlmostEqual(c["tariff"]["average_price"], 0.3)
        self.assertEqual(c["tariff"]["breakdown"][0]["label"], "谷")
        self.assertAlmostEqual(c["tariff"]["run_cost"], 2.4)

    def test_peak_and_flat_window(self):
        c = self.electric()["calc"]
        self.assertAlmostEqual(c["daily_kwh"], 4.0)
        self.assertAlmostEqual(c["daily_electricity_cost"], 3.3)
        self.assertAlmostEqual(c["tariff"]["run_cost"], 3.3)
        self.assertAlmostEqual(c["tariff"]["average_price"], 0.825)
        labels = {row["label"]: row for row in c["tariff"]["breakdown"]}
        self.assertAlmostEqual(labels["峰"]["cost"], 2.0)
        self.assertAlmostEqual(labels["平"]["cost"], 1.3)

    def test_window_wraps_midnight(self):
        item = self.electric(electricity={"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0, "start_time": "22:00"})
        c = item["calc"]
        self.assertAlmostEqual(c["daily_electricity_cost"], 1.9)
        labels = {row["label"]: row for row in c["tariff"]["breakdown"]}
        self.assertAlmostEqual(labels["平"]["cost"], 1.3)
        self.assertAlmostEqual(labels["谷"]["cost"], 0.6)

    def test_no_start_time_uses_weighted_average(self):
        item = self.electric(electricity={"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0})
        c = item["calc"]
        self.assertEqual(c["tariff_mode"], "tou-average")
        self.assertAlmostEqual(c["tariff"]["average_price"], 0.65)
        self.assertAlmostEqual(c["daily_electricity_cost"], 2.6)
        self.assertEqual(c["tariff"]["breakdown"], [])

    def test_standby_uses_average_price(self):
        item = self.electric(electricity={"enabled": True, "power_w": 0, "hours_per_day": 0, "days_per_week": 7, "standby_w": 100})
        c = item["calc"]
        self.assertAlmostEqual(c["standby_kwh"], 2.4)
        self.assertAlmostEqual(c["tariff"]["standby_cost"], 1.56)
        self.assertAlmostEqual(c["daily_electricity_cost"], 1.56)

    def test_flat_override_ignores_tariff(self):
        item = self.electric(electricity={"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0, "price": 0.5, "start_time": "19:00"})
        c = item["calc"]
        self.assertEqual(c["tariff_mode"], "flat")
        self.assertAlmostEqual(c["daily_electricity_cost"], 2.0)
        self.assertAlmostEqual(c["electricity_price"], 0.5)
        self.assertEqual(c["tariff"]["breakdown"][0]["label"], "固定")

    def test_weekly_schedule_scales_window(self):
        item = self.electric(electricity={"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 5, "standby_w": 0, "start_time": "19:00"})
        c = item["calc"]
        self.assertAlmostEqual(c["daily_kwh"], 20 / 7, places=3)
        self.assertAlmostEqual(c["daily_electricity_cost"], round(3.3 * 5 / 7, 2))


class TagLibraryTests(unittest.TestCase):
    SETTINGS = {
        "tags": [
            {
                "key": "digital",
                "label": "数码",
                "icon": "digital",
                "children": ["手机", "显卡", "内存", "CPU", "主板"],
            },
            {"key": "tag-pet", "label": "宠物用品", "icon": "other", "children": ["猫粮", "猫砂"]},
        ]
    }

    def test_default_tags_cover_new_subcategories(self):
        tags = calc.default_tags()
        digital = [tag for tag in tags if tag["key"] == "digital"][0]
        for name in ("显卡", "内存", "CPU", "主板", "硬盘", "显示器"):
            self.assertIn(name, digital["children"])

    def test_custom_primary_and_secondary(self):
        item = calc.normalize_item(
            {
                "name": "猫粮",
                "purchase_date": "2026-01-01",
                "price": 199,
                "life_value": 1,
                "life_unit": "month",
                "category": "tag-pet",
                "subcategory": "猫粮",
            },
            self.SETTINGS,
        )
        computed = calc.compute_item(item, today=TODAY, settings=self.SETTINGS)
        self.assertEqual(computed["category_label"], "宠物用品")
        self.assertEqual(computed["category_icon"], "other")
        self.assertEqual(computed["subcategory"], "猫粮")

    def test_custom_primary_unknown_without_settings(self):
        with self.assertRaises(calc.ValidationError):
            calc.normalize_item(
                {
                    "name": "x",
                    "purchase_date": "2026-01-01",
                    "price": 1,
                    "life_value": 1,
                    "category": "tag-pet",
                }
            )

    def test_normalize_tags_generates_key(self):
        tags = calc.normalize_tags([{"label": "宠物用品", "children": ["猫粮", "猫粮", " 猫砂 "]}])
        self.assertTrue(tags[0]["key"].startswith("tag-"))
        self.assertEqual(tags[0]["children"], ["猫粮", "猫砂"])

    def test_duplicate_tag_label_rejected(self):
        with self.assertRaises(calc.ValidationError):
            calc.normalize_tags(
                [
                    {"key": "a", "label": "重复"},
                    {"key": "b", "label": "重复"},
                ]
            )

    def test_category_label_helper(self):
        self.assertEqual(calc.category_label("tag-pet", self.SETTINGS), "宠物用品")
        self.assertEqual(calc.category_label("unknown", self.SETTINGS), "其他")


class TagTests(unittest.TestCase):
    def test_subcategory_is_kept(self):
        item = calc.normalize_item(
            {"name": "x", "purchase_date": "2026-01-01", "price": 1, "life_value": 1, "category": "digital", "subcategory": "电脑"}
        )
        self.assertEqual(item["subcategory"], "电脑")

    def test_subcategory_too_long(self):
        with self.assertRaises(calc.ValidationError) as ctx:
            calc.normalize_item(
                {"name": "x", "purchase_date": "2026-01-01", "price": 1, "life_value": 1, "subcategory": "字" * 25}
            )
        self.assertIn("subcategory", ctx.exception.fields)

    def test_start_time_validation(self):
        with self.assertRaises(calc.ValidationError) as ctx:
            calc.normalize_item(
                {
                    "name": "x",
                    "purchase_date": "2026-01-01",
                    "price": 1,
                    "life_value": 1,
                    "electricity": {"enabled": True, "power_w": 10, "start_time": "25:00"},
                }
            )
        self.assertIn("start_time", ctx.exception.fields)


class PaybackModeTests(unittest.TestCase):
    def test_saving_mode_counts_cumulative_savings(self):
        item = make(
            price=1000,
            life_value=2,
            life_unit="year",
            payback_mode="saving",
            alt_daily_cost=10,
            other_daily_cost=2,
            purchase_date=(TODAY - timedelta(days=99)).isoformat(),
        )
        c = item["calc"]
        self.assertAlmostEqual(c["net_daily_saving"], 8.0)
        self.assertAlmostEqual(c["savings_to_date"], 800.0)
        self.assertAlmostEqual(c["paid_back_amount"], 800.0)
        self.assertAlmostEqual(c["payback_ratio"], 0.8)
        self.assertEqual(c["payback_date"], (TODAY - timedelta(days=99) + timedelta(days=124)).isoformat())
        self.assertEqual(c["status"], "active")

    def test_saving_mode_caps_at_price(self):
        item = make(
            price=100,
            life_value=2,
            life_unit="year",
            payback_mode="saving",
            alt_daily_cost=10,
            purchase_date=(TODAY - timedelta(days=99)).isoformat(),
        )
        c = item["calc"]
        self.assertEqual(c["paid_back_amount"], 100.0)
        self.assertEqual(c["payback_ratio"], 1.0)
        self.assertEqual(c["status"], "paid_off")
        self.assertEqual(c["payback_days_left"], 0)

    def test_saving_mode_negative_saving_never_pays_back(self):
        item = make(
            price=1000,
            payback_mode="saving",
            alt_daily_cost=1,
            other_daily_cost=2,
        )
        c = item["calc"]
        self.assertAlmostEqual(c["net_daily_saving"], -1.0)
        self.assertEqual(c["payback_ratio"], 0.0)
        self.assertIsNone(c["payback_date"])
        self.assertEqual(c["savings_to_date"], -100.0)

    def test_saving_mode_includes_electricity_in_running_cost(self):
        item = make(
            price=1000,
            payback_mode="saving",
            alt_daily_cost=2,
            electricity={"enabled": True, "power_w": 1000, "hours_per_day": 1, "days_per_week": 7, "standby_w": 0},
        )
        c = item["calc"]
        self.assertAlmostEqual(c["net_daily_saving"], 1.4)

    def test_saving_mode_payback_date_is_inclusive(self):
        item = make(
            price=80,
            payback_mode="saving",
            alt_daily_cost=8,
            purchase_date=TODAY.isoformat(),
        )
        c = item["calc"]
        # 每天省 8 元，第 10 天累计 80 元，因此回本日是购买日 + 9 天。
        self.assertEqual(c["payback_date"], (TODAY + timedelta(days=9)).isoformat())


class ValidationTests(unittest.TestCase):
    def assert_field(self, payload, field):
        with self.assertRaises(calc.ValidationError) as ctx:
            calc.normalize_item(payload)
        self.assertIn(field, ctx.exception.fields)

    def test_requires_name(self):
        self.assert_field({"purchase_date": "2026-01-01", "price": 1, "life_value": 1}, "name")

    def test_requires_purchase_date(self):
        self.assert_field({"name": "x", "price": 1, "life_value": 1}, "purchase_date")

    def test_rejects_negative_price(self):
        self.assert_field({"name": "x", "purchase_date": "2026-01-01", "price": -1, "life_value": 1}, "price")

    def test_rejects_residual_above_price(self):
        self.assert_field(
            {"name": "x", "purchase_date": "2026-01-01", "price": 100, "residual": 200, "life_value": 1},
            "residual",
        )

    def test_rejects_zero_life(self):
        self.assert_field({"name": "x", "purchase_date": "2026-01-01", "price": 100, "life_value": 0}, "life_value")

    def test_rejects_too_many_hours(self):
        self.assert_field(
            {
                "name": "x",
                "purchase_date": "2026-01-01",
                "price": 100,
                "life_value": 1,
                "electricity": {"enabled": True, "power_w": 10, "hours_per_day": 30},
            },
            "hours_per_day",
        )

    def test_rejects_electricity_without_power(self):
        self.assert_field(
            {
                "name": "x",
                "purchase_date": "2026-01-01",
                "price": 100,
                "life_value": 1,
                "electricity": {"enabled": True, "power_w": 0, "standby_w": 0},
            },
            "power_w",
        )

    def test_unknown_category_is_rejected(self):
        with self.assertRaises(calc.ValidationError) as ctx:
            calc.normalize_item(
                {"name": "x", "purchase_date": "2026-01-01", "price": 1, "life_value": 1, "category": "spaceship"}
            )
        self.assertIn("category", ctx.exception.fields)

    def test_note_too_long(self):
        self.assert_field(
            {"name": "x", "purchase_date": "2026-01-01", "price": 1, "life_value": 1, "note": "字" * 501},
            "note",
        )

    def test_normalizes_dates(self):
        for text in ("2026/1/5", "2026.01.05", "2026-01-05", "2026-01-05T10:22:00"):
            item = calc.normalize_item(
                {"name": "x", "purchase_date": text, "price": 1, "life_value": 1, "life_unit": "day"}
            )
            self.assertEqual(item["purchase_date"], "2026-01-05")


class SummaryTests(unittest.TestCase):
    def test_summary_totals(self):
        a = make(price=1000, life_value=100, purchase_date=(TODAY - timedelta(days=49)).isoformat())
        b = make(
            price=2000,
            life_value=200,
            purchase_date=(TODAY - timedelta(days=99)).isoformat(),
            electricity={"enabled": True, "power_w": 1000, "hours_per_day": 1, "days_per_week": 7, "standby_w": 0},
        )
        s = calc.summarize([a, b])
        self.assertEqual(s["count"], 2)
        self.assertEqual(s["total_invested"], 3000.0)
        self.assertAlmostEqual(s["total_daily_depreciation"], 20.0)
        self.assertAlmostEqual(s["total_daily_electricity"], 0.6)
        self.assertAlmostEqual(s["total_daily_cost"], 20.6)
        self.assertAlmostEqual(s["total_accrued_cost"], 1560.0)
        self.assertAlmostEqual(s["monthly_total_cost"], round(20.6 * calc.MONTH_DAYS, 2))

    def test_summary_skips_archived(self):
        a = make()
        b = make(archived=True)
        s = calc.summarize([a, b])
        self.assertEqual(s["count"], 1)
        self.assertEqual(s["total_invested"], 3650.0)

    def test_summary_categories_sorted(self):
        items = [
            make(category="digital", price=100, life_value=100),
            make(category="appliance", price=500, life_value=100),
        ]
        s = calc.summarize(items)
        self.assertEqual(s["categories"][0]["key"], "appliance")
        self.assertEqual(s["categories"][0]["count"], 1)

    def test_empty_summary(self):
        s = calc.summarize([])
        self.assertEqual(s["count"], 0)
        self.assertEqual(s["total_daily_cost"], 0.0)
        self.assertEqual(s["categories"], [])


class TimelineTests(unittest.TestCase):
    def test_timeline_shape(self):
        item = make()
        series = calc.timeline(item, points=24, today=TODAY)
        self.assertGreaterEqual(len(series), 2)
        self.assertEqual(series[0]["day"], 1)
        self.assertEqual(series[-1]["day"], 365)
        self.assertAlmostEqual(series[0]["average"], 3650.0)
        self.assertAlmostEqual(series[-1]["average"], 10.0)
        self.assertAlmostEqual(series[-1]["planned"], 10.0)
        self.assertTrue(any(point["is_today"] for point in series))
        self.assertTrue(series[-1]["is_future"])
        self.assertEqual(series[0]["date"], item["calc"]["purchase_date"])

    def test_timeline_average_decreases_with_use(self):
        item = make(price=1000, life_value=100, other_daily_cost=1)
        series = calc.timeline(item, points=100, today=TODAY)
        self.assertGreater(series[0]["average"], series[-1]["average"])
        self.assertEqual(series[-1]["average"], 11.0)
        self.assertEqual(series[-1]["accrued"], 1100.0)


class DemoDataTests(unittest.TestCase):
    def test_demo_items_are_valid(self):
        items = calc.demo_items(TODAY)
        self.assertGreaterEqual(len(items), 6)
        for raw in items:
            computed = calc.compute_item(raw, today=TODAY)
            self.assertIn(computed["calc"]["status"], {"active", "paid_off", "overdue", "upcoming"})
            self.assertGreater(computed["calc"]["days_expected"], 0)

    def test_demo_items_have_variety(self):
        items = calc.demo_items(TODAY)
        categories = {item["category"] for item in items}
        self.assertGreaterEqual(len(categories), 4)
        self.assertTrue(any(item["electricity"]["enabled"] for item in items))
        self.assertTrue(any(item["payback_mode"] == "saving" for item in items))


if __name__ == "__main__":
    unittest.main()
