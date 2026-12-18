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


class SocketOwnerTests(unittest.TestCase):
    def test_parse_owner_fields(self):
        from netmeter.sockets import parse_socket_meta

        meta = parse_socket_meta(
            '0 0 192.168.1.10:8080 192.168.1.20:55000 '
            'users:(("python3",pid=1803,fd=5)) uid:1001 ino:5893687 sk:409f '
            'cgroup:/system.slice/dsh-web.service <->'
        )
        self.assertEqual(meta["uid"], 1001)
        self.assertEqual(meta["inode"], 5893687)
        self.assertEqual(meta["cgroup"], "/system.slice/dsh-web.service")
        self.assertEqual(meta["proc_name"], "python3")
        self.assertEqual(meta["pid"], 1803)

    def test_root_socket_without_uid_defaults_to_zero(self):
        from netmeter.sockets import parse_socket_meta

        meta = parse_socket_meta(
            '0 0 127.0.0.1:22 127.0.0.1:40174 ino:5110442 sk:1f20 '
            'cgroup:/system.slice/ssh.service <->'
        )
        self.assertEqual(meta["uid"], 0)
        self.assertEqual(meta["cgroup"], "/system.slice/ssh.service")

    def test_no_owner_metadata_stays_unknown(self):
        from netmeter.sockets import parse_socket_meta

        meta = parse_socket_meta("0 0 1.2.3.4:80 5.6.7.8:9999")
        self.assertIsNone(meta["uid"])
        self.assertEqual(meta["cgroup"], "")

    def test_service_labels(self):
        from netmeter.owners import describe_owner

        svc = describe_owner(0, "/system.slice/ssh.service")
        self.assertEqual(svc["label"], "ssh")
        self.assertEqual(svc["key"], "cg:0:/system.slice/ssh.service")
        docker = describe_owner(0, "/system.slice/docker-0123456789abcdef.scope")
        self.assertEqual(docker["label"], "Docker 容器 0123456789ab")
        app = describe_owner(1001, "/system.slice/trim_appcenter.service", "python3", 42)
        self.assertEqual(app["label"], "trim_appcenter · dsh")
        self.assertEqual(app["key"], "cg:1001:/system.slice/trim_appcenter.service")
        only_uid = describe_owner(1001)
        self.assertEqual(only_uid["key"], "uid:1001")


class ServiceTrackerTests(unittest.TestCase):
    def sock(self, port=5000, out=1000, inp=500, peer="192.168.1.5", uid=0,
             cgroup="/system.slice/media.service", proc="", pid=0, ip="192.168.1.10"):
        from netmeter.sockets import SocketStat

        return SocketStat(
            ip, port, peer, 443, out, inp,
            uid=uid, cgroup=cgroup, proc_name=proc, pid=pid,
        )

    def test_aggregate_by_service_and_class(self):
        tracker = PortTracker()
        first = tracker.update(
            [
                self.sock(port=8096, out=100, inp=10),
                self.sock(port=8080, out=50, inp=5),
                self.sock(port=443, out=10, inp=1, peer="8.8.8.8", cgroup="/system.slice/other.service"),
            ],
            1.0,
        )
        self.assertTrue(first["owner_supported"])
        self.assertEqual(len(first["by_service"]["__all__"]), 2)
        result = tracker.update(
            [
                self.sock(port=8096, out=1100, inp=210),
                self.sock(port=8080, out=550, inp=105),
                self.sock(port=443, out=210, inp=101, peer="8.8.8.8", cgroup="/system.slice/other.service"),
            ],
            2.0,
        )
        rows = result["by_service"]["__all__"]
        media = [r for r in rows if r["service_key"] == "cg:0:/system.slice/media.service"][0]
        self.assertEqual(media["tx_bytes"], 1500)
        self.assertEqual(media["tx_bps"], 750.0)
        self.assertEqual(media["tx_lan_bytes"], 1500)
        self.assertEqual(media["tx_wan_bytes"], 0)
        self.assertEqual(media["conns"], 2)
        self.assertEqual(sorted(media["ports"]), [8080, 8096])
        self.assertEqual(media["label"], "media")
        other = [r for r in rows if r["service_key"] == "cg:0:/system.slice/other.service"][0]
        self.assertEqual(other["tx_wan_bytes"], 200)
        self.assertEqual(other["tx_bps"], 100.0)

    def test_selected_iface_filters_services(self):
        tracker = PortTracker()
        tracker.update([], 1.0)
        sockets = [
            self.sock(ip="10.0.0.1", out=100, cgroup="/system.slice/eth0.service"),
            self.sock(ip="10.0.0.2", out=200, cgroup="/system.slice/eth1.service"),
        ]
        result = tracker.update(
            sockets, 1.0, {"10.0.0.1": "eth0", "10.0.0.2": "eth1"}, selected="eth0"
        )
        self.assertEqual([r["label"] for r in result["by_service"]["eth0"]], ["eth0"])
        self.assertEqual([r["label"] for r in result["by_service"]["eth1"]], ["eth1"])
        ports = result["ports"]
        self.assertEqual(len(ports), 1)

    def test_unowned_sockets_are_not_lumped_into_a_fake_service(self):
        tracker = PortTracker()
        result = tracker.update([self.sock(uid=None, cgroup="")], 1.0)
        self.assertFalse(result["owner_supported"])
        self.assertEqual(result["by_service"], {})
        self.assertEqual(result["unowned_sockets"], 1)


if __name__ == "__main__":
    unittest.main()
