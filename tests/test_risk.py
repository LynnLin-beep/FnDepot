import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.config import DEFAULT_CONFIG  # noqa: E402
from netmeter.risk import RiskEngine, piecewise  # noqa: E402

GB = 1024 ** 3


def make_stats(
    daily_gb,
    month_gb,
    ratio,
    sustained_share,
    conns,
    peers,
    night_share,
    minutes=7 * 1440,
    wan_share=0.0,
    wan_ratio=None,
):
    now = int(time.time())
    today = int(time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1)))
    tx_week = daily_gb * GB * 7
    rx_week = int(tx_week * (1 - ratio) / max(1e-6, ratio))
    wan_ratio = ratio if wan_ratio is None else wan_ratio
    wan_tx_week = tx_week * wan_share if wan_share > 0 else 0
    wan_rx_week = int(wan_tx_week * (1 - wan_ratio) / max(1e-6, wan_ratio)) if wan_tx_week else 0
    tx_month = month_gb * GB
    return {
        "now": now,
        "today": {
            "rx_bytes": rx_week // 7 // 2,
            "tx_bytes": tx_week // 7 * 2,
            "peak_tx_bps": 2.2e6,
            "seconds": 3600,
        },
        "month": {"rx_bytes": int(tx_month * (1 - ratio) / ratio), "tx_bytes": tx_month, "seconds": 86400 * 10},
        "last30": {"rx_bytes": int(tx_month * (1 - ratio) / ratio), "tx_bytes": tx_month, "days": 30},
        "last7": {
            "rx_bytes": rx_week,
            "tx_bytes": tx_week,
            "minutes": minutes,
            "sustained_minutes": int(minutes * sustained_share),
            "night_tx_bytes": int(tx_week * night_share),
            "night_tx_total": tx_week,
        },
        "conns_p95": conns,
        "peers_p95": peers,
        "sample_minutes_total": minutes,
        "first_sample_ts": now - 7 * 86400,
        "last_sample_ts": now,
        "wan": (
            {
                "today": {
                    "rx_bytes": wan_rx_week // 7 // 2,
                    "tx_bytes": int(wan_tx_week // 7 * 2),
                },
                "month": {
                    "rx_bytes": int(wan_rx_week * 30 / 7),
                    "tx_bytes": int(wan_tx_week * 30 / 7),
                },
                "last30": {
                    "rx_bytes": int(wan_rx_week * 30 / 7),
                    "tx_bytes": int(wan_tx_week * 30 / 7),
                    "days": 30,
                },
                "last7": {
                    "rx_bytes": wan_rx_week,
                    "tx_bytes": int(wan_tx_week),
                    "minutes": minutes,
                    "sustained_minutes": int(minutes * sustained_share * (1 if wan_share > 0.5 else 0)),
                    "night_tx_bytes": int(wan_tx_week * night_share),
                    "night_tx_total": int(wan_tx_week),
                },
            }
            if wan_share > 0
            else {}
        ),
        "class_coverage": 1.0 if wan_share > 0 else 0.0,
        "classified_share": 1.0 if wan_share > 0 else 0.0,
        "conns_wan_p95": int(conns * wan_share),
        "peers_wan_p95": int(peers * wan_share),
    }


def default_engine():
    return RiskEngine(DEFAULT_CONFIG["risk"])


class PiecewiseTests(unittest.TestCase):
    def test_edges(self):
        th = [30, 80, 150]
        self.assertEqual(piecewise(0, th), 0.0)
        self.assertAlmostEqual(piecewise(30, th), 0.33, places=3)
        self.assertAlmostEqual(piecewise(80, th), 0.66, places=3)
        self.assertAlmostEqual(piecewise(150, th), 1.0, places=3)
        self.assertEqual(piecewise(999, th), 1.0)
        self.assertLess(piecewise(10, th), piecewise(50, th))
        self.assertLess(piecewise(50, th), piecewise(140, th))

    def test_invalid_thresholds(self):
        self.assertEqual(piecewise(10, []), 0.0)


class RiskEngineTests(unittest.TestCase):
    def test_low_risk_home_user(self):
        engine = default_engine()
        stats = make_stats(5, 80, 0.12, 0.0, 60, 30, 0.04)
        live = {"ports": [{"port": 8893, "tx_bps": 1000, "peers": 1}], "tx_bps": 1000, "rx_bps": 9000}
        report = engine.evaluate("eth0", stats, live)
        self.assertLess(report["score"], 25)
        self.assertEqual(report["level"], "low")
        self.assertEqual(len(report["factors"]), 7)
        self.assertTrue(report["advice"])
        json.dumps(report, ensure_ascii=False)

    def test_high_risk_pcdn_user(self):
        engine = default_engine()
        stats = make_stats(200, 2500, 0.88, 0.75, 1400, 900, 0.55)
        live = {
            "ports": [
                {"port": 51413, "tx_bps": 2_000_000, "peers": 420},
                {"port": 443, "tx_bps": 50_000, "peers": 2},
            ],
            "tx_bps": 2_050_000,
            "rx_bps": 200_000,
        }
        report = engine.evaluate("eth0", stats, live)
        self.assertGreater(report["score"], 72)
        self.assertEqual(report["level"], "critical")
        self.assertIn("PCDN", report["summary"])
        keys = {f["key"] for f in report["factors"]}
        self.assertEqual(
            keys,
            {
                "uplink_ratio",
                "daily_upload",
                "monthly_upload",
                "sustained_uplink",
                "concurrency",
                "night",
                "port_profile",
            },
        )

    def test_score_monotonic(self):
        engine = default_engine()
        scores = []
        for daily in (2, 20, 60, 120, 400):
            report = engine.evaluate(
                "eth0",
                make_stats(daily, daily * 20, min(0.95, 0.05 + daily / 500), min(0.9, daily / 300),
                           min(1500, daily * 4), min(900, daily * 3), min(0.6, daily / 500)),
                {"ports": [], "tx_bps": 1},
            )
            scores.append(report["score"])
        self.assertEqual(scores, sorted(scores))

    def test_no_data(self):
        engine = default_engine()
        stats = {
            "now": int(time.time()),
            "today": {"rx_bytes": 0, "tx_bytes": 0, "peak_tx_bps": 0, "seconds": 60},
            "month": {"rx_bytes": 0, "tx_bytes": 0, "seconds": 60},
            "last30": {"rx_bytes": 0, "tx_bytes": 0, "days": 0},
            "last7": {
                "rx_bytes": 0,
                "tx_bytes": 0,
                "minutes": 0,
                "sustained_minutes": 0,
                "night_tx_bytes": 0,
                "night_tx_total": 0,
            },
            "conns_p95": 0,
            "peers_p95": 0,
            "sample_minutes_total": 0,
            "first_sample_ts": 0,
            "last_sample_ts": 0,
        }
        report = engine.evaluate("eth0", stats, None)
        self.assertEqual(report["score"], 0)
        self.assertEqual(report["confidence_label"], "无数据")
        self.assertEqual(report["level"], "low")

    def test_lan_heavy_upload_is_not_flagged(self):
        engine = default_engine()
        # 总量很吓人（200GB/天），但只有 1% 是公网，其余是内网传输
        stats = make_stats(
            200, 2500, 0.88, 0.75, 1400, 900, 0.55, wan_share=0.01, wan_ratio=0.05
        )
        report = engine.evaluate("eth0", stats, {"ports": [], "tx_bps": 1})
        self.assertEqual(report["basis"]["mode"], "wan")
        self.assertLess(report["score"], 25)
        self.assertEqual(report["level"], "low")

    def test_fallback_to_total_when_classification_missing(self):
        engine = default_engine()
        stats = make_stats(200, 2500, 0.88, 0.75, 1400, 900, 0.55)
        report = engine.evaluate("eth0", stats, {"ports": [], "tx_bps": 1})
        self.assertEqual(report["basis"]["mode"], "total")
        self.assertGreater(report["score"], 72)
        self.assertIn("全量", report["basis"]["label"])
        self.assertTrue(report["basis"]["note"])

    def test_wan_factors_are_labeled(self):
        engine = default_engine()
        stats = make_stats(200, 2500, 0.88, 0.75, 1400, 900, 0.55, wan_share=0.95)
        report = engine.evaluate("eth0", stats, {"ports": [], "tx_bps": 1})
        labels = [f["label"] for f in report["factors"]]
        self.assertTrue(any("公网" in label for label in labels), labels)
        self.assertTrue(report["metrics"]["classification_used"])

    def test_custom_thresholds_change_score(self):
        engine = default_engine()
        stats = make_stats(40, 400, 0.5, 0.2, 400, 200, 0.2)
        base = engine.evaluate("eth0", stats, None)["score"]
        engine.cfg = {
            "thresholds": {
                "daily_upload_gb": [1, 2, 3],
                "monthly_upload_gb": [1, 2, 3],
                "uplink_ratio": [0.05, 0.1, 0.2],
                "conns": [10, 20, 30],
                "peers": [10, 20, 30],
                "night_share": [0.01, 0.02, 0.03],
            },
            "weights": DEFAULT_CONFIG["risk"]["weights"],
        }
        tuned = engine.evaluate("eth0", stats, None)["score"]
        self.assertGreater(tuned, base)


if __name__ == "__main__":
    unittest.main()


class BoundedRiskTests(unittest.TestCase):
    def test_low_coverage_uses_public_and_unknown_upper(self):
        engine = default_engine()
        stats = make_stats(45, 1200, 0.55, 0.5, 400, 200, 0.3, wan_share=0.03)
        # 模拟大量容器/UDP 未识别：已识别份额只有 3%
        stats["class_coverage"] = 0.05
        stats["classified_share"] = 0.05
        stats["upload_classified_share"] = 0.03
        stats["download_classified_share"] = 0.08
        report = engine.evaluate("eth0", stats)
        self.assertEqual(report["basis"]["mode"], "wan")
        self.assertTrue(report["basis"].get("bounded"))
        self.assertGreaterEqual(report["score_upper"], report["score"])
        self.assertIn("未识别流量未计入", report["basis"]["note"])
        self.assertIn("全部视为公网", report["basis"]["note"])

    def test_no_pcdn_unknown_traffic_does_not_inflate_main_score(self):
        engine = default_engine()
        # 本机没有 PCDN：总上传很大，但已识别公网上行很小，其余是内网/UDP/容器
        stats = make_stats(40, 1200, 0.55, 0.5, 400, 200, 0.3, wan_share=0.005)
        stats["class_coverage"] = 0.01
        stats["classified_share"] = 0.01
        stats["upload_classified_share"] = 0.005
        stats["download_classified_share"] = 0.02
        report = engine.evaluate("eth0", stats)
        self.assertEqual(report["level"], "low")
        self.assertLess(report["score"], 25)
        self.assertGreater(report["score_upper"], 50)
        self.assertTrue(report["basis"]["bounded"])
