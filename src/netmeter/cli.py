"""命令行入口：serve / sample / report / demo / doctor / export。"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import signal
import socket
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .config import Config, data_dir
from .procfs import human_bytes, list_ifaces, read_net_dev
from .risk import RiskEngine
from .sampler import Sampler
from .sockets import collect_sockets, ss_available
from .store import Store, local_midnight
from .web import make_server, make_unix_server


def _log_factory(path: str | None):
    if not path:
        return lambda message: print(
            "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), message), file=sys.stderr, flush=True
        )

    def logger(message: str) -> None:
        line = "[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
        sys.stderr.write(line)
        sys.stderr.flush()
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass

    return logger


def _open(args):
    cfg = Config(Path(args.data_dir).expanduser() if args.data_dir else None)
    store = Store(cfg.dir / "netmeter.db")
    return cfg, store


def cmd_serve(args) -> int:
    cfg, store = _open(args)
    logger = _log_factory(args.log_file)
    bind = args.bind or cfg.get("bind", "0.0.0.0")
    port = int(args.port or cfg.get("port", 18473))

    sampler = Sampler(cfg, store, logger)
    try:
        httpd, app = make_server(cfg, store, sampler, bind, port)
    except OSError as exc:
        print("无法监听 %s:%s —— %s" % (bind, port, exc), file=sys.stderr)
        print("请检查端口是否被占用，或使用 --port 指定其它端口。", file=sys.stderr)
        return 2

    unixd = None
    if getattr(args, "socket", None):
        try:
            unixd, _ = make_unix_server(cfg, store, sampler, args.socket, app=app)
            threading.Thread(target=unixd.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True).start()
        except OSError as exc:
            print("无法监听统一网关 Socket %s —— %s" % (args.socket, exc), file=sys.stderr)
            httpd.server_close()
            return 2

    if args.pid_file:
        try:
            Path(args.pid_file).write_text(str(os.getpid()), encoding="utf-8")
        except OSError as exc:
            logger("写入 pid 文件失败: %s" % exc)

    sampler.start()
    host_for_url = "127.0.0.1" if bind in ("0.0.0.0", "::") else bind
    logger("NetMeter %s 已启动: http://%s:%s/ （数据目录 %s）" % (__version__, host_for_url, port, cfg.dir))
    if unixd is not None:
        logger("统一网关已监听: %s" % args.socket)

    stopping = {"flag": False}

    def _shutdown(signum, frame):  # noqa: ARG001
        if stopping["flag"]:
            return
        stopping["flag"] = True
        logger("收到信号 %s，正在停止…" % signum)
        sampler.stop()
        # shutdown() 会等待 serve_forever 退出，不能在主线程的信号处理里直接调用
        threading.Thread(target=httpd.shutdown, daemon=True).start()
        if unixd is not None:
            threading.Thread(target=unixd.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        sampler.stop()
        sampler.join(timeout=3)
        try:
            httpd.server_close()
        except OSError:
            pass
        if unixd is not None:
            try:
                unixd.server_close()
            except OSError:
                pass
            try:
                Path(args.socket).unlink()
            except OSError:
                pass
        if args.pid_file:
            try:
                Path(args.pid_file).unlink()
            except OSError:
                pass
        logger("已退出")
    return 0


def cmd_sample(args) -> int:
    cfg, store = _open(args)
    dev = read_net_dev()
    if not dev:
        print("/proc/net/dev 不可读", file=sys.stderr)
        return 1
    iface = args.iface or str(cfg.get("iface") or "auto")
    if iface == "auto" or iface not in dev:
        from .procfs import default_route_iface

        iface = default_route_iface() or next(iter(dev.keys()))
    first = dev[iface]
    time.sleep(max(1.0, float(args.interval)))
    second = read_net_dev().get(iface, first)
    dt = max(0.001, float(args.interval))
    rx = max(0, second["rx_bytes"] - first["rx_bytes"]) / dt
    tx = max(0, second["tx_bytes"] - first["tx_bytes"]) / dt
    sockets, error = collect_sockets()
    print(
        json.dumps(
            {
                "iface": iface,
                "interval_s": dt,
                "rx_bps": rx,
                "tx_bps": tx,
                "rx_human": human_bytes(rx) + "/s",
                "tx_human": human_bytes(tx) + "/s",
                "tcp_sockets": len(sockets),
                "ss_error": error,
            },
            ensure_ascii=False,
        )
    )
    return 0


def cmd_report(args) -> int:
    cfg, store = _open(args)
    iface = args.iface or str(cfg.get("iface") or "auto")
    if iface == "auto":
        from .procfs import default_route_iface

        iface = default_route_iface() or ""
    now = int(time.time())
    today = store.totals(iface, local_midnight(now), now + 60)
    rows = store.daily(iface, args.days)
    print("网卡: %s" % iface)
    print("今日: 下行 %s / 上行 %s（峰值上行 %s/s）" % (
        human_bytes(today["rx_bytes"]), human_bytes(today["tx_bytes"]), human_bytes(today["peak_tx_bps"])))
    print("")
    print(
        "%-12s %12s %12s %12s %12s %12s"
        % ("日期", "下行", "上行", "公网上行", "内网上行", "峰值上行")
    )
    for row in rows:
        total = row["rx_bytes"] + row["tx_bytes"]
        ratio = (row["tx_bytes"] / total * 100) if total else 0
        print(
            "%-12s %12s %12s %12s %12s %12s"
            % (
                row["day"],
                human_bytes(row["rx_bytes"]),
                human_bytes(row["tx_bytes"]),
                human_bytes(row.get("tx_wan_bytes", 0)),
                human_bytes(row.get("tx_lan_bytes", 0)),
                human_bytes(row["peak_tx_bps"]) + "/s",
            )
        )
    print("")
    stats = store.risk_stats(iface, now, float(cfg.section("risk").get("sustained_tx_mbps", 8)) * 1e6 / 8)
    engine = RiskEngine(cfg.section("risk"))
    report = engine.evaluate(iface, stats, None)
    print("PCDN 风险: %.1f / 100 —— %s（参考概率：%s）" % (
        report["score"], report["level_label"], report["probability_band"]))
    print(report["summary"])
    for factor in report["factors"]:
        print("  - %-16s 实测 %-22s 贡献 %5.1f 分" % (
            factor["label"], factor["measured"], factor["points"]))
    return 0


def cmd_demo(args) -> int:
    cfg, store = _open(args)
    iface = args.iface or "eth0"
    now = int(time.time())
    end = now - now % 60
    start = end - args.days * 86400
    existing = store.totals(iface, start, end)["minutes"]
    if existing > 10 and not args.force:
        print(
            "演示数据已存在（%d 分钟）。如需重建请加 --force。" % existing,
            file=sys.stderr,
        )
        return 1
    if args.force:
        store.purge_iface(iface)
    rnd = random.Random(20260101)
    rows = []
    class_rows = []
    pcdn_start = end - 3 * 86400
    for ts in range(start, end, 60):
        tm = time.localtime(ts)
        hour = tm.tm_hour + tm.tm_min / 60.0
        # 普通家用：晚间下载高峰，其余时段轻载
        dl_bps = (0.045 + 0.32 * math.exp(-((hour - 21.0) ** 2) / 10.0)) * 1.0e6
        dl_bps *= 0.55 + rnd.random() * 0.9
        up_bps = 70e3 * (0.4 + rnd.random())
        if ts >= pcdn_start:
            # 模拟 PCDN：稳定的高上行 + 大量并发
            up_bps = 2.1e6 * (0.85 + rnd.random() * 0.3)
            dl_bps = (0.25 + rnd.random() * 0.2) * 1e6
        rx = int(dl_bps * 60)
        tx = int(up_bps * 60)
        rows.append((ts, iface, rx, tx, dl_bps, up_bps, 12))
        # 普通日：适量内网互传；PCDN 日：几乎全部是公网上行
        if ts >= pcdn_start:
            wan_tx, wan_rx = 0.97, 0.35
        else:
            wan_tx, wan_rx = 0.68, 0.78
        tx_wan = int(tx * wan_tx)
        rx_wan = int(rx * wan_rx)
        class_rows.append((ts, iface, rx - rx_wan, tx - tx_wan, rx_wan, tx_wan))
    store.bulk_insert_minute(rows)
    store.bulk_insert_class(class_rows)

    port_rows = []
    ports = [(51413, 0.62, 140), (6881, 0.18, 90), (443, 0.10, 8), (8899, 0.02, 3), (44500, 0.08, 40)]
    port_start = end - min(2 * 86400, args.days * 86400)
    for ts in range(port_start, end, 300):
        is_pcdn = ts >= pcdn_start
        total_tx = 2.1e6 * 300 if is_pcdn else 90e3 * 300
        for port, share, peers in ports:
            tx = int(total_tx * share)
            rx = int(tx * 0.08)
            if is_pcdn and port in (51413, 6881):
                tx_wan, rx_wan = int(tx * 0.98), int(rx * 0.9)
                peers_wan = int(peers * 0.95)
            else:
                tx_wan, rx_wan = int(tx * 0.55), int(rx * 0.6)
                peers_wan = int(peers * 0.4)
            port_rows.append(
                (ts, port, tx, rx, tx - tx_wan, tx_wan, rx - rx_wan, rx_wan, peers, peers)
            )
    store.bulk_insert_port(port_rows)

    conn_rows = []
    for ts in range(end - 7 * 86400, end, 3600):
        if ts >= pcdn_start:
            conn_rows.append((ts, 820, 430, 760, 420, 60, 10))
        else:
            conn_rows.append((ts, 48, 26, 20, 12, 28, 14))
    store.bulk_insert_conn(conn_rows)

    for hour in range(72, 0, -1):
        ts = end - hour * 3600
        score = 78.0 if ts >= pcdn_start else 26.0
        level = "critical" if score >= 72 else "watch"
        store.insert_risk(ts, iface, score, level, json.dumps({"score": score, "level": level}))
    store.set_meta("demo_seeded_at", str(end))
    print(
        "已生成演示数据：网卡 %s，%d 天，%d 条分钟记录。启动服务后选择该网卡即可查看。"
        % (iface, args.days, len(rows))
    )
    return 0


def cmd_doctor(args) -> int:
    cfg = Config(Path(args.data_dir).expanduser() if args.data_dir else None)
    problems = 0
    print("NetMeter %s 环境自检" % __version__)
    print("Python: %s" % sys.version.split()[0])
    if sys.version_info < (3, 8):
        print("  [FAIL] 需要 Python 3.8+")
        problems += 1
    else:
        print("  [ OK ] Python 版本满足要求")
    print("数据目录: %s" % cfg.dir)
    try:
        probe = cfg.dir / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print("  [ OK ] 数据目录可写")
    except OSError as exc:
        print("  [FAIL] 数据目录不可写: %s" % exc)
        problems += 1
    dev = read_net_dev()
    if dev:
        print("  [ OK ] /proc/net/dev 可读，网卡 %d 个" % len(dev))
    else:
        print("  [FAIL] /proc/net/dev 不可读")
        problems += 1
    print("网卡列表:")
    for info in list_ifaces():
        print(
            "  - %-12s %-15s %-6s %s"
            % (
                info["name"],
                info.get("ipv4") or "-",
                info.get("state"),
                ("%s Mbps" % int(info["speed_mbps"])) if info.get("speed_mbps") else "",
            )
        )
    if ss_available():
        sockets, error = collect_sockets()
        if error:
            print("  [WARN] ss 可用但执行失败：%s（端口级统计将降级）" % error)
        else:
            print(
                "  [ OK ] ss 可用，当前 established TCP 连接 %d 条（可做公网/内网拆分）"
                % len(sockets)
            )
    else:
        print("  [WARN] 未找到 ss（iproute2），端口排行不可用；网卡统计不受影响")
    try:
        store = Store(cfg.dir / "netmeter.db")
        print("  [ OK ] 数据库可写：%s" % (cfg.dir / "netmeter.db"))
        print("  [INFO] 分钟记录 %d 行" % store.stats()["minute_rows"])
    except Exception as exc:  # noqa: BLE001
        print("  [FAIL] 数据库初始化失败：%s" % exc)
        problems += 1
    port = int(cfg.get("port", 18473))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("0.0.0.0", port))
        print("  [ OK ] 端口 %d 可用" % port)
    except OSError:
        print("  [WARN] 端口 %d 已被占用（可能服务正在运行）" % port)
    finally:
        sock.close()
    print("")
    print("结论: %s" % ("存在需要处理的问题" if problems else "环境正常，可以启动服务"))
    return 1 if problems else 0


def cmd_export(args) -> int:
    cfg, store = _open(args)
    iface = args.iface or str(cfg.get("iface") or "auto")
    if iface == "auto":
        from .procfs import default_route_iface

        iface = default_route_iface() or ""
    now = int(time.time())
    if args.granularity == "day":
        rows = store.daily(iface, 400)
        print("day,iface,download_bytes,upload_bytes,upload_wan_bytes,upload_lan_bytes,peak_upload_bps,minutes")
        for row in rows:
            print("%s,%s,%d,%d,%d,%d,%d,%d" % (
                row["day"], iface, row["rx_bytes"], row["tx_bytes"],
                row.get("tx_wan_bytes", 0), row.get("tx_lan_bytes", 0),
                row["peak_tx_bps"], row["minutes"]))
    elif args.granularity == "month":
        rows = store.monthly(iface, 13)
        print("month,iface,download_bytes,upload_bytes,upload_wan_bytes,upload_lan_bytes,peak_upload_bps,minutes")
        for row in rows:
            print("%s,%s,%d,%d,%d,%d,%d,%d" % (
                row["month"], iface, row["rx_bytes"], row["tx_bytes"],
                row.get("tx_wan_bytes", 0), row.get("tx_lan_bytes", 0),
                row["peak_tx_bps"], row["minutes"]))
    else:
        start = now - args.hours * 3600
        print("timestamp,datetime,iface,download_bytes,upload_bytes,download_wan_bytes,download_lan_bytes,upload_wan_bytes,upload_lan_bytes")
        for row in store.series(iface, start, now + 60, 60):
            print("%d,%s,%s,%d,%d,%d,%d,%d,%d" % (
                row["t"], time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(row["t"])),
                iface, row["rx_bytes"], row["tx_bytes"],
                row.get("rx_wan_bytes", 0), row.get("rx_lan_bytes", 0),
                row.get("tx_wan_bytes", 0), row.get("tx_lan_bytes", 0)))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="netmeter",
        description="流量哨兵：网卡/端口实时速率、区间流量统计与 PCDN 风险评估",
    )
    parser.add_argument("--version", action="version", version="NetMeter %s" % __version__)
    parser.add_argument("--data-dir", default=os.environ.get("NETMETER_DATA_DIR"), help="数据目录")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="启动 Web 服务（含采样线程）")
    serve.add_argument("--bind", default=None, help="监听地址，默认 0.0.0.0")
    serve.add_argument("--port", type=int, default=None, help="监听端口，默认读配置/18473")
    serve.add_argument("--pid-file", default=None)
    serve.add_argument("--log-file", default=None)
    serve.add_argument("--socket", default=None, help="统一网关 Unix Socket 路径（可选）")
    serve.set_defaults(func=cmd_serve)

    sample = sub.add_parser("sample", help="单次采样并打印实时速率")
    sample.add_argument("--iface", default=None)
    sample.add_argument("--interval", type=float, default=1.0)
    sample.set_defaults(func=cmd_sample)

    report = sub.add_parser("report", help="终端报表（日汇总 + 风险）")
    report.add_argument("--iface", default=None)
    report.add_argument("--days", type=int, default=7)
    report.set_defaults(func=cmd_report)

    demo = sub.add_parser("demo", help="生成演示数据（用于预览界面）")
    demo.add_argument("--iface", default="eth0")
    demo.add_argument("--days", type=int, default=45)
    demo.add_argument("--force", action="store_true")
    demo.set_defaults(func=cmd_demo)

    doctor = sub.add_parser("doctor", help="环境自检")
    doctor.set_defaults(func=cmd_doctor)

    export = sub.add_parser("export", help="导出 CSV 到标准输出")
    export.add_argument("--iface", default=None)
    export.add_argument("--granularity", choices=["minute", "day", "month"], default="day")
    export.add_argument("--hours", type=int, default=24)
    export.set_defaults(func=cmd_export)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 1
    return args.func(args)
