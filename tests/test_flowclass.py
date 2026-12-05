import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.flowclass import classify_peer  # noqa: E402


class FlowClassTests(unittest.TestCase):
    def test_private_ipv4_is_lan(self):
        for ip in ("10.0.0.1", "172.16.5.4", "172.31.255.254", "192.168.1.10", "192.168.255.1"):
            self.assertEqual(classify_peer(ip), "lan", ip)

    def test_public_ipv4_is_wan(self):
        for ip in ("8.8.8.8", "1.1.1.1", "223.5.5.5", "114.114.114.114"):
            self.assertEqual(classify_peer(ip), "wan", ip)

    def test_cgnat_is_wan(self):
        self.assertEqual(classify_peer("100.64.0.1"), "wan")
        self.assertEqual(classify_peer("100.127.255.254"), "wan")

    def test_ipv6(self):
        self.assertEqual(classify_peer("2001:4860:4860::8888"), "wan")
        self.assertEqual(classify_peer("2408:8210::1"), "wan")
        self.assertEqual(classify_peer("fd00::1"), "lan")
        self.assertEqual(classify_peer("fe80::1"), "lan")
        self.assertEqual(classify_peer("::1"), "lan")

    def test_loopback(self):
        self.assertEqual(classify_peer("127.0.0.1"), "lan")
        self.assertEqual(classify_peer("127.1.2.3"), "lan")

    def test_unknown_inputs(self):
        for value in (None, "", "*", "-", "0.0.0.0", "::", "not-an-ip"):
            self.assertEqual(classify_peer(value), "unknown", repr(value))

    def test_zone_id_stripped(self):
        self.assertEqual(classify_peer("fe80::1%eth0"), "lan")


if __name__ == "__main__":
    unittest.main()
