"""日摊 · 命令行入口。"""

from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import sys
import threading
from pathlib import Path

from . import __version__, calc
from .store import Store
from .web import STATIC_DIR, create_server


def default_data_dir() -> Path:
    env = os.environ.get("DAILYCOST_DATA_DIR")
    if env:
        return Path(env)
    return Path.home() / ".dailycost"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dailycost", description="日摊 · 生活成本账本")
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="启动 Web 服务")
    serve.add_argument("--bind", default=os.environ.get("DAILYCOST_BIND", "0.0.0.0"), help="监听地址，默认 0.0.0.0")
    serve.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DAILYCOST_PORT", "8897")),
        help="监听端口，默认 8897",
    )
    serve.add_argument("--data-dir", default=None, help="数据目录，默认 ~/.dailycost")
    serve.add_argument("--quiet", action="store_true", help="不打印请求日志")

    demo = sub.add_parser("demo", help="写入一组示例数据")
    demo.add_argument("--data-dir", default=None)
    demo.add_argument("--reset", action="store_true", help="先清空全部数据")

    doctor = sub.add_parser("doctor", help="环境自检")
    doctor.add_argument("--data-dir", default=None)
    doctor.add_argument("--port", type=int, default=8897)

    export = sub.add_parser("export", help="导出全部数据到标准输出")
    export.add_argument("--data-dir", default=None)
    export.add_argument("--format", choices=("json", "csv"), default="json")

    return parser


def cmd_serve(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "dailycost.db")
    httpd, _app = create_server(store, host=args.bind, port=args.port)
    host, port = httpd.server_address[:2]
    printable = "127.0.0.1" if host in ("0.0.0.0", "") else host
    print("日摊已启动：http://%s:%s  （数据目录 %s）" % (printable, port, data_dir), flush=True)

    stopping = {"flag": False}

    def stop(_signum, _frame):
        if stopping["flag"]:
            return
        stopping["flag"] = True
        print("正在停止…", flush=True)
        # shutdown() 不能在运行 serve_forever() 的同一线程里调用，
        # 否则会自己等自己，只能被 SIGKILL 收场。
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, stop)
        except (ValueError, OSError):
            pass

    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    store = Store(data_dir / "dailycost.db")
    if args.reset:
        store.reset()
    count = store.seed_demo()
    print("已写入 %d 条示例数据到 %s" % (count, data_dir / "dailycost.db"))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    checks = []

    checks.append(("Python 版本", sys.version.split()[0], sys.version_info >= (3, 8)))
    try:
        import sqlite3

        checks.append(("SQLite", sqlite3.sqlite_version, True))
    except Exception as exc:  # noqa: BLE001
        checks.append(("SQLite", str(exc), False))

    static_ok = (STATIC_DIR / "index.html").is_file() and (STATIC_DIR / "app.js").is_file()
    checks.append(("前端资源", str(STATIC_DIR), static_ok))

    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        probe = data_dir / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        checks.append(("数据目录可写", str(data_dir), True))
    except Exception as exc:  # noqa: BLE001
        checks.append(("数据目录可写", str(exc), False))

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            free = sock.connect_ex(("127.0.0.1", args.port)) != 0
        checks.append(("端口 %d" % args.port, "空闲" if free else "已被占用", free))
    except OSError as exc:
        checks.append(("端口 %d" % args.port, str(exc), False))

    width = max(len(name) for name, _, _ in checks)
    for name, detail, ok in checks:
        print("%s %s  %s" % ("✓" if ok else "✗", name.ljust(width), detail))
    return 0 if all(ok for _, _, ok in checks) else 1


def cmd_export(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    store = Store(data_dir / "dailycost.db")
    if args.format == "csv":
        from .web import App

        app = App(store)
        sys.stdout.write(app.export_csv())
    else:
        json.dump(store.export_data(), sys.stdout, ensure_ascii=False, indent=2)
        sys.stdout.write("\n")
    return 0


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "serve":
        return cmd_serve(args)
    if args.command == "demo":
        return cmd_demo(args)
    if args.command == "doctor":
        return cmd_doctor(args)
    if args.command == "export":
        return cmd_export(args)
    parser.print_help()
    return 1
