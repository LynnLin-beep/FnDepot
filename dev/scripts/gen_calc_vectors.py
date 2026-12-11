#!/usr/bin/env python3
"""生成 Python ↔ JavaScript 计算一致性测试向量。

用法：python3 scripts/gen_calc_vectors.py
输出：tests/fixtures/calc_vectors.json
"""

from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dailycost import calc  # noqa: E402

TODAY = date(2026, 12, 7)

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


def case(name, payload, settings=None, today=None):
    raw = calc.normalize_item(payload, settings or {})
    computed = calc.compute_item(raw, today=today or TODAY, settings=settings or {})
    return {
        "name": name,
        "today": (today or TODAY).isoformat(),
        "settings": settings or {},
        "input": raw,
        "calc": computed["calc"],
    }


def random_cases(count=80, seed=20261207):
    rng = random.Random(seed)
    units = ["day", "month", "year"]
    categories = list(calc.CATEGORIES)
    modes = ["usage", "saving"]
    cases = []
    for index in range(count):
        purchase = date(2018, 1, 1) + timedelta(days=rng.randint(0, 3200))
        life_unit = rng.choice(units)
        if life_unit == "day":
            life_value = rng.choice([1, 7, 30, 90, 120, 365, 500])
        elif life_unit == "month":
            life_value = rng.choice([1, 3, 6, 12, 18, 24, 36])
        else:
            life_value = rng.choice([1, 2, 3, 5, 8, 10, 12])
        price = round(rng.uniform(0, 12000), 2)
        residual = round(price * rng.choice([0, 0, 0, 0.1, 0.2, 0.35]), 2)
        elec_enabled = rng.random() < 0.65
        payload = {
            "name": "随机物品 %d" % index,
            "category": rng.choice(categories),
            "subcategory": rng.choice(["电脑", "空调", "厨房电器", "座椅", ""]),
            "purchase_date": purchase.isoformat(),
            "price": price,
            "residual": residual,
            "life_value": life_value,
            "life_unit": life_unit,
            "payback_mode": rng.choice(modes),
            "alt_daily_cost": round(rng.uniform(0, 40), 2),
            "other_daily_cost": round(rng.uniform(0, 3), 2),
            "electricity": {
                "enabled": elec_enabled,
                "power_w": round(rng.uniform(0, 3000), 1),
                "hours_per_day": round(rng.uniform(0, 24), 2),
                "days_per_week": rng.choice([0, 1, 2, 3, 5, 6, 7]),
                "standby_w": round(rng.uniform(0, 30), 1),
                "price": rng.choice([None, None, 0.28, 0.56, 0.6, 0.88]),
                "start_time": rng.choice([None, None, "00:00", "07:00", "09:00", "18:30", "19:00", "21:30", "22:00"]),
            },
        }
        settings = {
            "electricity_price": rng.choice([0.3, 0.5, 0.6, 0.75]),
            "payback_mode": rng.choice(modes),
            "tariff": TARIFF if rng.random() < 0.5 else {"enabled": False, "segments": TARIFF["segments"]},
        }
        try:
            cases.append(case("random-%d" % index, payload, settings))
        except calc.ValidationError:
            continue
    return cases


def main():
    cases = [
        case(
            "basic",
            {
                "name": "基础",
                "purchase_date": (TODAY - timedelta(days=99)).isoformat(),
                "price": 3650,
                "life_value": 365,
                "life_unit": "day",
            },
        ),
        case(
            "residual",
            {
                "name": "残值",
                "purchase_date": (TODAY - timedelta(days=49)).isoformat(),
                "price": 1000,
                "residual": 400,
                "life_value": 100,
                "life_unit": "day",
            },
        ),
        case(
            "month-end",
            {
                "name": "月末",
                "purchase_date": "2026-01-31",
                "price": 500,
                "life_value": 1,
                "life_unit": "month",
            },
        ),
        case(
            "leap-year",
            {
                "name": "闰日",
                "purchase_date": "2024-02-29",
                "price": 500,
                "life_value": 1,
                "life_unit": "year",
            },
        ),
        case(
            "electricity",
            {
                "name": "电费",
                "purchase_date": "2025-01-01",
                "price": 3299,
                "residual": 800,
                "life_value": 10,
                "life_unit": "year",
                "electricity": {
                    "enabled": True,
                    "power_w": 780,
                    "hours_per_day": 6,
                    "days_per_week": 5,
                    "standby_w": 1.5,
                    "price": 0.56,
                },
            },
        ),
        case(
            "saving",
            {
                "name": "替代节省",
                "purchase_date": (TODAY - timedelta(days=100)).isoformat(),
                "price": 1000,
                "life_value": 3,
                "life_unit": "year",
                "payback_mode": "saving",
                "alt_daily_cost": 10,
                "other_daily_cost": 2,
            },
        ),
        case(
            "future",
            {
                "name": "未来",
                "purchase_date": (TODAY + timedelta(days=30)).isoformat(),
                "price": 999,
                "life_value": 2,
                "life_unit": "year",
            },
        ),
        case(
            "zero-price",
            {
                "name": "白送",
                "purchase_date": "2026-01-01",
                "price": 0,
                "life_value": 1,
                "life_unit": "year",
            },
        ),
    ]
    for name, payload in (
        (
            "tariff-valley",
            {
                "name": "谷段",
                "purchase_date": "2025-06-01",
                "price": 3000,
                "life_value": 8,
                "life_unit": "year",
                "electricity": {"enabled": True, "power_w": 1000, "hours_per_day": 8, "days_per_week": 7, "standby_w": 0, "start_time": "00:00"},
            },
        ),
        (
            "tariff-peak",
            {
                "name": "峰平",
                "purchase_date": "2025-06-01",
                "price": 3000,
                "life_value": 8,
                "life_unit": "year",
                "electricity": {"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0, "start_time": "19:00"},
            },
        ),
        (
            "tariff-wrap",
            {
                "name": "跨零点",
                "purchase_date": "2025-06-01",
                "price": 3000,
                "life_value": 8,
                "life_unit": "year",
                "electricity": {"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0, "start_time": "22:00"},
            },
        ),
        (
            "tariff-average",
            {
                "name": "平均",
                "purchase_date": "2025-06-01",
                "price": 3000,
                "life_value": 8,
                "life_unit": "year",
                "electricity": {"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0},
            },
        ),
        (
            "tariff-standby",
            {
                "name": "待机",
                "purchase_date": "2025-06-01",
                "price": 3000,
                "life_value": 8,
                "life_unit": "year",
                "electricity": {"enabled": True, "power_w": 0, "hours_per_day": 0, "days_per_week": 7, "standby_w": 100},
            },
        ),
        (
            "tariff-flat-override",
            {
                "name": "固定价",
                "purchase_date": "2025-06-01",
                "price": 3000,
                "life_value": 8,
                "life_unit": "year",
                "electricity": {"enabled": True, "power_w": 1000, "hours_per_day": 4, "days_per_week": 7, "standby_w": 0, "price": 0.5, "start_time": "19:00"},
            },
        ),
    ):
        cases.append(case(name, payload, {"electricity_price": 0.6, "tariff": TARIFF}))

    cases.extend(random_cases())
    out = ROOT / "tests" / "fixtures" / "calc_vectors.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    print("写入 %d 条测试向量 -> %s" % (len(cases), out.relative_to(ROOT)))


if __name__ == "__main__":
    main()
