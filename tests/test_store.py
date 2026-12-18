import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.store import Store, local_midnight  # noqa: E402
from tests.helpers import seed_minutes  # noqa: E402


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_sample_and_minute_aggregation(self):
        base = 1_700_000_000 - 1_700_000_000 % 60
        self.assertTrue(self.store.insert_sample(base, "eth0", 1000, 100, 1.0, 0.1, 1000, 100))
        self.assertTrue(self.store.insert_sample(base + 5, "eth0", 2000, 200, 2.0, 0.2, 3000, 300))
        self.assertFalse(self.store.insert_sample(base + 5, "eth0", 9999, 999, 0, 0, 0, 0))
        self.assertTrue(self.store.insert_sample(base + 60, "eth0", 500, 50, 0.5, 0.05, 3500, 350))

        totals = self.store.totals("eth0", base, base + 120)
        self.assertEqual(totals["rx_bytes"], 3500)
        self.assertEqual(totals["tx_bytes"], 350)
        self.assertEqual(totals["minutes"], 2)
        self.assertEqual(totals["peak_tx_bps"], 0.2)

        series = self.store.series("eth0", base, base + 120, 60)
        self.assertEqual(len(series), 2)
        self.assertEqual(series[0]["rx_bytes"], 3000)

    def test_ports_and_risk_history(self):
        now = int(time.time())
        self.store.insert_ports(now, [
            {"port": 51413, "tx_bytes": 6000, "rx_bytes": 100, "conns": 4, "peers": 9},
            {"port": 443, "tx_bytes": 100, "rx_bytes": 900, "conns": 2, "peers": 2},
        ])
        rows = self.store.ports_range(now - 3600, now + 3600)
        self.assertEqual(rows[0]["port"], 51413)
        self.assertEqual(rows[0]["tx_bytes"], 6000)
        self.assertEqual(rows[0]["conns"], 4)

        self.store.insert_risk(now, "eth0", 61.5, "high", "{}")
        self.store.insert_risk(now, "eth0", 66.0, "high", '{"score":66}')
        history = self.store.risk_history("eth0", 2)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["score"], 66.0)

        self.store.add_event(now, "warning", "risk", "测试告警")
        events = self.store.events()
        self.assertEqual(events[0]["message"], "测试告警")

    def test_port_range_lookup(self):
        now = int(time.time())
        self.store.insert_ports(now, [
            {"port": 51413, "tx_bytes": 6000, "rx_bytes": 600, "tx_lan_bytes": 1000,
             "tx_wan_bytes": 5000, "rx_lan_bytes": 100, "rx_wan_bytes": 500,
             "conns": 4, "peers": 9},
            {"port": 443, "tx_bytes": 1000, "rx_bytes": 90000, "tx_lan_bytes": 100,
             "tx_wan_bytes": 900, "rx_lan_bytes": 30000, "rx_wan_bytes": 60000,
             "conns": 2, "peers": 2},
        ])
        data = self.store.port_range(51413, now - 60, now + 120)
        self.assertTrue(data["found"])
        self.assertEqual(data["tx_bytes"], 6000)
        self.assertEqual(data["tx_wan_bytes"], 5000)
        self.assertEqual(data["share_of_port_tx"], 6000 / 7000)
        self.assertEqual(data["conns"], 4)
        missing = self.store.port_range(65000, now - 60, now + 120)
        self.assertFalse(missing["found"])

    def test_daily_and_monthly(self):
        start, end = seed_minutes(self.store, minutes=180)
        rows = self.store.daily("eth0", 7)
        self.assertTrue(rows)
        self.assertEqual(sum(r["tx_bytes"] for r in rows), 180 * 10 * 1024 * 1024)
        self.assertEqual(sum(r["rx_bytes"] for r in rows), 180 * 40 * 1024 * 1024)
        for row in rows:
            self.assertRegex(row["day"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(sum(r["minutes"] for r in rows), 180)

        monthly = self.store.monthly("eth0", 3)
        self.assertTrue(monthly)
        self.assertRegex(monthly[-1]["month"], r"^\d{4}-\d{2}$")
        self.assertGreaterEqual(sum(m["tx_bytes"] for m in monthly), 180 * 10 * 1024 * 1024)

    def test_all_ifaces_aggregate(self):
        start, end = seed_minutes(self.store, iface="eth0", minutes=60, tx_per_min=10 * 1024 * 1024)
        seed_minutes(self.store, iface="eth1", minutes=60, tx_per_min=20 * 1024 * 1024)
        totals = self.store.totals("all", start, end + 60)
        self.assertEqual(totals["tx_bytes"], 60 * 30 * 1024 * 1024)
        self.assertEqual(totals["minutes"], 60)
        daily = self.store.daily("all", 7)
        self.assertEqual(sum(row["tx_bytes"] for row in daily), 60 * 30 * 1024 * 1024)
        monthly = self.store.monthly("all", 3)
        self.assertEqual(sum(row["tx_bytes"] for row in monthly), 60 * 30 * 1024 * 1024)
        stats = self.store.risk_stats("all", sustained_bps=100000)
        self.assertEqual(stats["last7"]["minutes"], 60)
        self.assertEqual(stats["last7"]["sustained_minutes"], 60)

    def test_risk_stats(self):
        start, end = seed_minutes(self.store, minutes=120)
        stats = self.store.risk_stats("eth0", int(time.time()), sustained_bps=100_000)
        self.assertGreater(stats["last7"]["minutes"], 100)
        self.assertEqual(stats["last7"]["sustained_minutes"], stats["last7"]["minutes"])
        self.assertGreater(stats["today"]["tx_bytes"], 0)
        self.assertGreaterEqual(stats["conns_p95"], 0)
        # 阈值高于所有分钟均值时不应计入
        stats2 = self.store.risk_stats("eth0", int(time.time()), sustained_bps=10 * 1024 * 1024)
        self.assertEqual(stats2["last7"]["sustained_minutes"], 0)

    def test_housekeeping_retention(self):
        now = int(time.time())
        old = now - 10 * 86400
        self.store.insert_sample(old, "eth0", 10, 10, 1, 1, 10, 10)
        self.store.insert_ports(old, [{"port": 80, "tx_bytes": 1, "rx_bytes": 1, "conns": 1, "peers": 1}])
        self.store.housekeeping(now, {
            "raw_retention_days": 1,
            "minute_retention_days": 1,
            "port_retention_days": 1,
            "conn_retention_days": 1,
        })
        self.assertEqual(self.store.totals("eth0", old - 60, old + 60)["minutes"], 0)
        self.assertEqual(self.store.ports_range(old - 60, old + 60), [])

    def test_meta_and_stats(self):
        self.store.set_meta("k", "v")
        self.assertEqual(self.store.get_meta("k"), "v")
        self.assertIsNone(self.store.get_meta("missing"))
        info = self.store.stats()
        self.assertGreater(info["db_bytes"], 0)

    def test_recent_samples_order(self):
        now = int(time.time())
        for i in range(3):
            self.store.insert_sample(now - 10 + i, "eth0", i + 1, i + 1, 1, 1, 0, 0)
        rows = self.store.recent_samples("eth0", 10)
        self.assertEqual([r["rx_bps"] for r in rows], [1.0, 2.0, 3.0])

    def test_class_totals_and_series(self):
        base = 1_700_000_000 - 1_700_000_000 % 60
        self.store.insert_sample(base, "eth0", 1000, 500, 1, 1, 1000, 500)
        self.store.insert_class(base, "eth0", 100, 50, 900, 450)
        self.store.insert_sample(base + 60, "eth0", 2000, 1000, 1, 1, 3000, 1500)
        self.store.insert_class(base + 60, "eth0", 200, 100, 1800, 900)

        totals = self.store.totals("eth0", base, base + 120)
        self.assertEqual(totals["rx_lan_bytes"], 300)
        self.assertEqual(totals["tx_lan_bytes"], 150)
        self.assertEqual(totals["rx_wan_bytes"], 2700)
        self.assertEqual(totals["tx_wan_bytes"], 1350)
        self.assertEqual(totals["rx_bytes"], 3000)
        self.assertEqual(totals["tx_bytes"], 1500)
        self.assertLessEqual(totals["rx_unclassified_bytes"], 1)

        series = self.store.series("eth0", base, base + 120, 60)
        self.assertEqual(series[0]["rx_lan_bytes"], 100)
        self.assertEqual(series[0]["tx_wan_bytes"], 450)
        self.assertEqual(series[1]["rx_wan_bytes"], 1800)

    def test_class_daily(self):
        start, end = seed_minutes(self.store, minutes=30, wan_share=0.75)
        rows = self.store.daily("eth0", 2)
        self.assertTrue(rows)
        row = rows[0]
        self.assertGreater(row["tx_wan_bytes"], row["tx_lan_bytes"])
        self.assertEqual(
            row["tx_wan_bytes"] + row["tx_lan_bytes"] + row["tx_unclassified_bytes"],
            row["tx_bytes"],
        )

    def test_conn_class_columns(self):
        now = int(time.time()) - int(time.time()) % 60
        self.store.insert_conn(now, 100, 40, 80, 30, 20, 10)
        row = self.store._conn().execute(
            "SELECT * FROM conn_minute WHERE ts=?", (now,)
        ).fetchone()
        self.assertEqual(row["conns_wan"], 80)
        self.assertEqual(row["peers_wan"], 30)

    def test_migrate_v1_schema(self):
        path = Path(self.tmp.name) / "old.db"
        raw = sqlite3.connect(path)
        raw.executescript(
            """
            CREATE TABLE port_minute (
                ts INTEGER NOT NULL, port INTEGER NOT NULL,
                tx INTEGER NOT NULL DEFAULT 0, rx INTEGER NOT NULL DEFAULT 0,
                conns INTEGER NOT NULL DEFAULT 0, peers INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (ts, port)
            ) WITHOUT ROWID;
            CREATE TABLE conn_minute (
                ts INTEGER PRIMARY KEY, conns INTEGER NOT NULL DEFAULT 0,
                peers INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        raw.commit()
        raw.close()

        store = Store(path)
        cols = {row[1] for row in store._conn().execute("PRAGMA table_info(port_minute)")}
        self.assertIn("tx_wan", cols)
        self.assertIn("rx_lan", cols)
        conn_cols = {row[1] for row in store._conn().execute("PRAGMA table_info(conn_minute)")}
        self.assertIn("conns_wan", conn_cols)
        store.insert_ports(int(time.time()), [
            {"port": 80, "tx_bytes": 10, "rx_bytes": 20, "tx_lan_bytes": 3, "tx_wan_bytes": 7,
             "rx_lan_bytes": 5, "rx_wan_bytes": 15, "conns": 1, "peers": 1}
        ])
        store.close()

    def test_local_midnight(self):
        ts = local_midnight()
        self.assertEqual(time.localtime(ts).tm_hour, 0)
        self.assertEqual(time.localtime(ts).tm_min, 0)


    def test_residual_is_never_guessed_as_wan(self):
        base = 1_700_000_000 - 1_700_000_000 % 60
        self.store.insert_sample(base, "eth0", 1000, 100, 1.0, 0.1, 1000, 100)
        self.store.insert_class(base, "eth0", 100, 10, 200, 20)
        self.store.set_iface_role("eth0", "wan", base)
        totals = self.store.totals("eth0", base, base + 60)
        # 实测到的公网/内网保持原值，其余保留为未归因，不再按接口角色放大
        self.assertEqual(totals["rx_wan_bytes"], 200)
        self.assertEqual(totals["rx_lan_bytes"], 100)
        self.assertEqual(totals["tx_wan_bytes"], 20)
        self.assertEqual(totals["tx_lan_bytes"], 10)
        self.assertEqual(totals["rx_unclassified_bytes"], 700)
        self.assertEqual(totals["tx_unclassified_bytes"], 70)
        # 切换接口角色不应改变已经实测的归类结果
        self.store.set_iface_role("eth0", "lan", base + 1)
        totals2 = self.store.totals("eth0", base, base + 60)
        self.assertEqual(totals2["rx_wan_bytes"], 200)
        self.assertEqual(totals2["rx_lan_bytes"], 100)
        self.assertEqual(totals2["rx_unclassified_bytes"], 700)

    def test_large_internal_relay_not_counted_as_wan(self):
        base = 1_700_000_200 - 1_700_000_200 % 60
        # 约 1GB 内网中转（例如 NAS 观影/容器），主机 ss 未抓到，只看到 1KB 公网与 10MB 内网
        self.store.insert_sample(base, "eth0", 0, 1000 * 1024 * 1024, 0, 1, 0, 1000 * 1024 * 1024)
        self.store.insert_class(base, "eth0", 10 * 1024 * 1024, 0, 1024, 0)
        self.store.set_iface_role("eth0", "wan", base)
        totals = self.store.totals("eth0", base, base + 60)
        self.assertEqual(totals["rx_wan_bytes"], 1024)
        self.assertEqual(totals["rx_lan_bytes"], 10 * 1024 * 1024)
        self.assertEqual(totals["tx_wan_bytes"], 0)
        self.assertGreater(totals["tx_unclassified_bytes"], 900 * 1024 * 1024)
        self.assertLess(totals["tx_wan_bytes"], totals["tx_unclassified_bytes"])

    def test_risk_uses_measured_wan_and_bounds_unknown(self):
        now = int(time.time())
        base = now - now % 60
        # 已识别：小公网 + 大内网；大量残余未归因（模拟 Docker/局域网中转）
        self.store.insert_sample(base, "eth0", 0, 100 * 1024 * 1024, 0, 1, 0, 100 * 1024 * 1024)
        self.store.insert_class(base, "eth0", 90 * 1024 * 1024, 0, 1 * 1024 * 1024, 1024)
        stats = self.store.risk_stats("eth0", now, sustained_bps=1)
        self.assertEqual(stats["wan"]["today"]["tx_bytes"], 1024)
        self.assertLess(stats["upload_classified_share"], 0.5)
        self.assertAlmostEqual(
            stats["wan"]["last7"]["rx_lan_bytes"],
            90 * 1024 * 1024,
            delta=1024,
        )

    def test_service_minute_and_totals(self):
        base = 1_700_000_300 - 1_700_000_300 % 60
        service = {
            "service_key": "cg:0:/system.slice/jellyfin.service",
            "label": "jellyfin",
            "uid": 0,
            "user": "",
            "cgroup": "/system.slice/jellyfin.service",
            "process": "jellyfin",
            "pids": [123, 456],
            "ports": [8096, 443],
            "tx_bytes": 600,
            "rx_bytes": 60,
            "tx_lan_bytes": 500,
            "tx_wan_bytes": 100,
            "rx_lan_bytes": 50,
            "rx_wan_bytes": 10,
            "conns": 3,
        }
        self.store.insert_services(base, "eth0", [service])
        self.store.insert_services(base + 5, "eth0", [service])
        self.store.insert_services(base, "eth1", [service])
        rows = self.store.service_totals("eth0", base, base + 60)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["tx_bytes"], 1200)
        self.assertEqual(row["tx_lan_bytes"], 1000)
        self.assertEqual(row["tx_wan_bytes"], 200)
        self.assertEqual(row["conns"], 3)
        self.assertEqual(row["label"], "jellyfin")
        self.assertEqual(row["ports"], [8096, 443])
        self.assertEqual(row["pids"], [123, 456])
        traffic = self.store.service_traffic("eth0", base, base + 60)
        self.assertEqual(traffic["tx_bytes"], 1200)
        all_rows = self.store.service_totals("all", base, base + 60)
        self.assertEqual(all_rows[0]["tx_bytes"], 1800)
        all_traffic = self.store.service_traffic("all", base, base + 60)
        self.assertEqual(all_traffic["tx_bytes"], 1800)
        # 清理后保留元信息但区间流量清零
        self.store.housekeeping(base + 10 * 86400, {"raw_retention_days": 1, "minute_retention_days": 1, "port_retention_days": 1, "conn_retention_days": 1})
        self.assertEqual(self.store.service_totals("eth0", base, base + 60), [])


if __name__ == "__main__":
    unittest.main()
