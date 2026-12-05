import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter import procfs  # noqa: E402

SAMPLE = """Inter-|   Receive                                                |  Transmit
 face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets errs drop fifo colls carrier compressed
    lo: 5004167766 8066862    0    0    0     0          0         0 5004167766 8066862    0    0    0     0       0          0
enp2s0: 62707265955 43868485    2    3    0     0          0     81501 8380382915 9942454    1    2    0     0       0          0
 docker0:       0       0    0    0    0     0          0         0        0       0    0    2    0     0       0          0
"""

ROUTE = """Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT
eth0\t00000000\t0100A8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0
eth0\t0000A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0
wlan0\t00000000\t0100A8C0\t0003\t0\t0\t600\t00000000\t0\t0\t0
"""


class ProcfsTests(unittest.TestCase):
    def test_parse_net_dev(self):
        data = procfs.parse_net_dev(SAMPLE)
        self.assertIn("enp2s0", data)
        self.assertEqual(data["enp2s0"]["rx_bytes"], 62707265955)
        self.assertEqual(data["enp2s0"]["rx_errs"], 2)
        self.assertEqual(data["enp2s0"]["tx_drop"], 2)
        self.assertNotIn("face", data)

    def test_parse_route(self):
        self.assertEqual(procfs.parse_route(ROUTE), "eth0")

    def test_parse_route_empty(self):
        self.assertIsNone(procfs.parse_route("Iface\tDestination\n"))
        self.assertIsNone(procfs.parse_route(""))

    def test_human_bytes(self):
        self.assertEqual(procfs.human_bytes(0), "0 B")
        self.assertEqual(procfs.human_bytes(1024), "1.00 KB")
        self.assertEqual(procfs.human_bytes(1536), "1.50 KB")
        self.assertEqual(procfs.human_bytes(1024 ** 3), "1.00 GB")

    def test_is_virtual(self):
        prefixes = ["docker", "br-", "veth"]
        self.assertTrue(procfs.is_virtual("docker0", prefixes))
        self.assertTrue(procfs.is_virtual("br-abc123", prefixes))
        self.assertFalse(procfs.is_virtual("eth0", prefixes))

    def test_list_ifaces_returns_dicts(self):
        items = procfs.list_ifaces()
        self.assertTrue(isinstance(items, list))
        for item in items:
            self.assertIn("name", item)


if __name__ == "__main__":
    unittest.main()
