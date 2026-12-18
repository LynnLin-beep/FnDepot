import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.config import Config  # noqa: E402
from netmeter.sampler import Sampler  # noqa: E402
from netmeter.sockets import SocketStat  # noqa: E402
from netmeter.store import Store  # noqa: E402


class SamplerServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(Path(self.tmp.name))
        self.cfg.update({"sample_interval": 1})
        self.store = Store(Path(self.tmp.name) / "netmeter.db")
        self.sampler = Sampler(self.cfg, self.store)
        self.sampler._ip_iface = {"192.168.1.10": "eth0", "192.168.1.11": "eth1"}

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_collect_ports_stores_service_and_measured_class_only(self):
        import netmeter.sampler as sampler_mod

        original = sampler_mod.collect_sockets
        rounds = [
            [
                SocketStat(
                    "192.168.1.10", 8096, "192.168.1.50", 55555, 1000, 100,
                    peer_class="lan", uid=0, cgroup="/system.slice/media.service",
                ),
                SocketStat(
                    "192.168.1.10", 443, "8.8.8.8", 443, 200, 100,
                    peer_class="wan", uid=0, cgroup="/system.slice/proxy.service",
                ),
            ],
            [
                SocketStat(
                    "192.168.1.10", 8096, "192.168.1.50", 55555, 11000, 1100,
                    peer_class="lan", uid=0, cgroup="/system.slice/media.service",
                ),
                SocketStat(
                    "192.168.1.10", 443, "8.8.8.8", 443, 700, 600,
                    peer_class="wan", uid=0, cgroup="/system.slice/proxy.service",
                ),
            ],
        ]
        calls = []

        def fake_collect(timeout=4.0, classifier=None):
            calls.append(1)
            return rounds[min(len(calls) - 1, 1)], None

        sampler_mod.collect_sockets = fake_collect
        try:
            t = time.time()
            self.sampler._collect_ports("eth0", t, int(t), ["eth0"])
            self.sampler._collect_ports("eth0", t + 1, int(t) + 1, ["eth0"])
        finally:
            sampler_mod.collect_sockets = original

        rows = self.store.service_totals("eth0", int(t) - 60, int(t) + 120)
        by_label = {r["label"]: r for r in rows}
        self.assertEqual(by_label["media"]["tx_bytes"], 10000)
        self.assertEqual(by_label["media"]["tx_lan_bytes"], 10000)
        self.assertEqual(by_label["media"]["tx_wan_bytes"], 0)
        self.assertEqual(by_label["proxy"]["tx_bytes"], 500)
        self.assertEqual(by_label["proxy"]["tx_wan_bytes"], 500)

        snap = self.sampler.snapshot("eth0")
        self.assertTrue(snap["service_owner_supported"])
        labels = [s["label"] for s in snap["services"]]
        self.assertIn("media", labels)
        self.assertEqual(snap["services"][0]["label"], "media")
        # 分类速率只来自实测 TCP：内网 10000/1 与公网 500/1，不因接口总量差额被放大
        rates = self.sampler._class_rates["eth0"]
        self.assertAlmostEqual(rates["tx_lan_bps"], 10000.0)
        self.assertAlmostEqual(rates["tx_wan_bps"], 500.0)

    def test_aggregate_services_across_interfaces(self):
        a = {
            "service_key": "cg:0:/system.slice/media.service",
            "label": "media", "uid": 0, "user": "", "cgroup": "/system.slice/media.service",
            "process": "", "pids": [1], "ports": [8096],
            "tx_bytes": 100, "rx_bytes": 10, "tx_lan_bytes": 100, "tx_wan_bytes": 0,
            "rx_lan_bytes": 10, "rx_wan_bytes": 0,
            "tx_bps": 10.0, "rx_bps": 1.0, "tx_lan_bps": 10.0, "tx_wan_bps": 0.0,
            "rx_lan_bps": 1.0, "rx_wan_bps": 0.0, "conns": 1,
            "peers": 1, "peers_lan": 1, "peers_wan": 0,
        }
        b = dict(a, ports=[443], tx_bytes=200, tx_bps=20.0, conns=2)
        self.sampler._services_by_iface = {"eth0": [a], "eth1": [b]}
        snap = self.sampler.snapshot("all")
        self.assertEqual(len(snap["services"]), 1)
        row = snap["services"][0]
        self.assertEqual(row["tx_bytes"], 300)
        self.assertAlmostEqual(row["tx_bps"], 30.0)
        self.assertEqual(row["ports"], [443, 8096])
        self.assertEqual(row["conns"], 3)


if __name__ == "__main__":
    unittest.main()
