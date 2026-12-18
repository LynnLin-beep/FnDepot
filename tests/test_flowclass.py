import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.flowclass import PeerClassifier, classify_peer  # noqa: E402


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

    def test_ipv4_mapped_ipv6_uses_ipv4_rules(self):
        self.assertEqual(classify_peer("::ffff:192.168.1.5"), "lan")
        self.assertEqual(classify_peer("::ffff:8.8.8.8"), "wan")
        self.assertEqual(classify_peer("::ffff:100.64.0.1"), "wan")

    def test_global_ipv6_on_local_prefix_is_lan(self):
        from ipaddress import ip_network
        nets = [ip_network("2408:8210:c30:efa1::/64")]
        self.assertEqual(classify_peer("2408:8210:c30:efa1::42", lan_networks=nets), "lan")
        self.assertEqual(classify_peer("2408:8210:c30:efa2::42", lan_networks=nets), "wan")

    def test_neighbor_global_ipv6_is_lan(self):
        peers = {"2408:8210:c30:efa1::42"}
        self.assertEqual(PeerClassifier(peers).classify("2408:8210:c30:efa1::42"), "lan")
        self.assertEqual(PeerClassifier(peers).classify("2001:4860:4860::8888"), "wan")


if __name__ == "__main__":
    unittest.main()
