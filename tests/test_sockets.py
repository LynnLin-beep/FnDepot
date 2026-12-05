import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from netmeter.sockets import PortTracker, parse_ss_output, split_addr  # noqa: E402

SS_SAMPLE = """0      0      192.168.10.133:34216 192.168.10.40:7863 
	 cubic wscale:10,7 rto:204 rtt:1.304/0.287 bytes_sent:3590934 bytes_acked:3590935 bytes_received:19342 segs_out:2544
0      0      192.168.10.133:3080  192.168.10.42:52430
	 cubic wscale:9,7 rto:280 bytes_sent:129 bytes_acked:129 bytes_received:1639 segs_out:11
0      0      [2408:8210::274]:443 [2408:8210::999]:51234
	 cubic bytes_acked:2048 bytes_received:4096
0      0      192.168.10.133:3080  192.168.10.95:* 
	 cubic bytes_acked:0 bytes_received:0
"""


class SocketParsingTests(unittest.TestCase):
    def test_split_addr(self):
        self.assertEqual(split_addr("1.2.3.4:80"), ("1.2.3.4", 80))
        self.assertEqual(split_addr("[::1]:443"), ("::1", 443))
        self.assertEqual(split_addr("[fe80::1%eth0]:22"), ("fe80::1", 22))
        self.assertEqual(split_addr("*:*"), ("*", 0))
        self.assertEqual(split_addr("1.2.3.4:*"), ("1.2.3.4", 0))

    def test_parse(self):
        sockets = parse_ss_output(SS_SAMPLE)
        self.assertEqual(len(sockets), 4)
        first = sockets[0]
        self.assertEqual(first.local_port, 34216)
        self.assertEqual(first.peer_port, 7863)
        self.assertEqual(first.bytes_out, 3590935)
        self.assertEqual(first.bytes_in, 19342)
        self.assertEqual(sockets[2].local_ip, "2408:8210::274")
        self.assertEqual(sockets[2].peer_port, 51234)

    def test_header_skipped(self):
        text = "State Recv-Q Send-Q Local Address:Port Peer Address:Port\n"
        self.assertEqual(parse_ss_output(text), [])


class PortTrackerTests(unittest.TestCase):
    def make(self, port=5000, out=1000, inp=500, ip="192.168.1.10", peer="8.8.8.8"):
        from netmeter.sockets import SocketStat

        return SocketStat(ip, port, peer, 443, out, inp)

    def test_baseline_then_delta(self):
        tracker = PortTracker()
        first = tracker.update([self.make(out=1000, inp=500)], 5.0)
        self.assertEqual(first["ports"][5000]["tx_bytes"], 0)
        second = tracker.update([self.make(out=6000, inp=1500)], 5.0)
        port = second["ports"][5000]
        self.assertEqual(port["tx_bytes"], 5000)
        self.assertEqual(port["tx_bps"], 1000.0)
        self.assertEqual(port["rx_bytes"], 1000)
        self.assertEqual(port["rx_bps"], 200.0)
        self.assertEqual(port["peers"], 1)
        self.assertEqual(second["conns"], 1)

    def test_counter_reset_does_not_go_negative(self):
        tracker = PortTracker()
        tracker.update([self.make(out=100000)], 5.0)
        result = tracker.update([self.make(out=100)], 5.0)
        self.assertEqual(result["ports"][5000]["tx_bytes"], 0)

    def test_closed_socket_removed(self):
        tracker = PortTracker()
        tracker.update([self.make()], 5.0)
        tracker.update([], 5.0)
        self.assertEqual(tracker._prev, {})

    def test_local_ip_filter(self):
        tracker = PortTracker()
        sockets = [self.make(port=1111, ip="10.0.0.1"), self.make(port=2222, ip="10.0.0.2")]
        result = tracker.update(
            sockets, 1.0, {"10.0.0.1": "eth0", "10.0.0.2": "eth1"}, selected="eth0"
        )
        self.assertIn(1111, result["ports"])
        self.assertNotIn(2222, result["ports"])
        self.assertEqual(result["conns"], 1)
        self.assertIn("eth0", result["by_iface"])
        self.assertIn("eth1", result["by_iface"])  # 网卡级分类聚合覆盖全部网卡

    def test_peers_ignore_loopback(self):
        tracker = PortTracker()
        result = tracker.update([self.make(peer="127.0.0.1")], 1.0)
        self.assertEqual(result["ports"][5000]["peers"], 0)


if __name__ == "__main__":
    unittest.main()
