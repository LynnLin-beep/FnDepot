"""SQLite 存储层。

表设计（时间统一为 UTC 秒级 epoch）：

raw          原始采样（默认保留 3 天），用于精确回看与导出
minute       分钟聚合（默认保留 400 天），所有统计/风险计算的底座
port_minute  端口分钟聚合（默认保留 7 天）
service_minute 服务/进程归属的分钟聚合（默认保留 7 天）
service_info 服务归属描述（名称、UID、cgroup、端口）
conn_minute  全局并发连接数/对端数分钟快照（默认保留 60 天）
risk_hour    风险评估历史（每小时一条）
events       告警事件
meta         键值元数据
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

ALL_IFACE = "all"

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw (
    ts       INTEGER NOT NULL,
    iface    TEXT    NOT NULL,
    rx       INTEGER NOT NULL DEFAULT 0,
    tx       INTEGER NOT NULL DEFAULT 0,
    rx_pps   REAL    NOT NULL DEFAULT 0,
    tx_pps   REAL    NOT NULL DEFAULT 0,
    rx_tot   INTEGER NOT NULL DEFAULT 0,
    tx_tot   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, iface)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS minute (
    ts       INTEGER NOT NULL,
    iface    TEXT    NOT NULL,
    rx       INTEGER NOT NULL DEFAULT 0,
    tx       INTEGER NOT NULL DEFAULT 0,
    peak_rx  REAL    NOT NULL DEFAULT 0,
    peak_tx  REAL    NOT NULL DEFAULT 0,
    n        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, iface)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_minute_iface_ts ON minute (iface, ts);

CREATE TABLE IF NOT EXISTS port_minute (
    ts       INTEGER NOT NULL,
    port     INTEGER NOT NULL,
    tx       INTEGER NOT NULL DEFAULT 0,
    rx       INTEGER NOT NULL DEFAULT 0,
    tx_lan   INTEGER NOT NULL DEFAULT 0,
    tx_wan   INTEGER NOT NULL DEFAULT 0,
    rx_lan   INTEGER NOT NULL DEFAULT 0,
    rx_wan   INTEGER NOT NULL DEFAULT 0,
    conns    INTEGER NOT NULL DEFAULT 0,
    peers    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, port)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_port_minute_ts ON port_minute (ts);

CREATE TABLE IF NOT EXISTS service_minute (
    ts          INTEGER NOT NULL,
    iface       TEXT    NOT NULL,
    service_key TEXT    NOT NULL,
    tx          INTEGER NOT NULL DEFAULT 0,
    rx          INTEGER NOT NULL DEFAULT 0,
    tx_lan      INTEGER NOT NULL DEFAULT 0,
    tx_wan      INTEGER NOT NULL DEFAULT 0,
    rx_lan      INTEGER NOT NULL DEFAULT 0,
    rx_wan      INTEGER NOT NULL DEFAULT 0,
    conns       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, iface, service_key)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_service_minute_ts ON service_minute (ts);

CREATE TABLE IF NOT EXISTS service_info (
    service_key TEXT PRIMARY KEY,
    label       TEXT NOT NULL DEFAULT '',
    detail      TEXT NOT NULL DEFAULT '{}',
    updated_at  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS conn_minute (
    ts       INTEGER PRIMARY KEY,
    conns    INTEGER NOT NULL DEFAULT 0,
    peers    INTEGER NOT NULL DEFAULT 0,
    conns_wan INTEGER NOT NULL DEFAULT 0,
    peers_wan INTEGER NOT NULL DEFAULT 0,
    conns_lan INTEGER NOT NULL DEFAULT 0,
    peers_lan INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS class_minute (
    ts       INTEGER NOT NULL,
    iface    TEXT    NOT NULL,
    rx_lan   INTEGER NOT NULL DEFAULT 0,
    tx_lan   INTEGER NOT NULL DEFAULT 0,
    rx_wan   INTEGER NOT NULL DEFAULT 0,
    tx_wan   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, iface)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_class_minute_iface_ts ON class_minute (iface, ts);

CREATE TABLE IF NOT EXISTS iface_role (
    iface      TEXT PRIMARY KEY,
    role       TEXT NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS risk_hour (
    ts       INTEGER NOT NULL,
    iface    TEXT    NOT NULL,
    score    REAL    NOT NULL DEFAULT 0,
    level    TEXT    NOT NULL DEFAULT '',
    detail   TEXT    NOT NULL DEFAULT '{}',
    PRIMARY KEY (ts, iface)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    level    TEXT    NOT NULL,
    kind     TEXT    NOT NULL,
    message  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_ts ON events (ts);

CREATE TABLE IF NOT EXISTS meta (
    key      TEXT PRIMARY KEY,
    value    TEXT NOT NULL
);
"""


# 只展示从 socket 实测到的公网/内网字节；接口计数器与实测分类的差额
# 保留为“未归因”。不再按默认路由/接口角色把残余猜成公网，避免把
# 局域网中转、Docker、UDP 或短连接流量误算成公网上行。
MINUTE_CLASS_VIEW = """
DROP VIEW IF EXISTS minute_class;
CREATE VIEW minute_class AS
SELECT m.ts, m.iface, m.rx, m.tx, m.peak_rx, m.peak_tx, m.n,
       COALESCE(c.rx_lan,0) AS rx_lan,
       COALESCE(c.tx_lan,0) AS tx_lan,
       COALESCE(c.rx_wan,0) AS rx_wan,
       COALESCE(c.tx_wan,0) AS tx_wan
FROM minute m
LEFT JOIN class_minute c ON c.ts=m.ts AND c.iface=m.iface;
"""


# ---------------------------------------------------------------- time utils
def local_midnight(ts: int | None = None) -> int:
    now = time.time() if ts is None else float(ts)
    tm = time.localtime(now)
    return int(time.mktime((tm.tm_year, tm.tm_mon, tm.tm_mday, 0, 0, 0, 0, 0, -1)))


def local_month_start(ts: int | None = None) -> int:
    now = time.time() if ts is None else float(ts)
    tm = time.localtime(now)
    return int(time.mktime((tm.tm_year, tm.tm_mon, 1, 0, 0, 0, 0, 0, -1)))


def local_day_str(ts) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(float(ts)))


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._local = threading.local()
        self._lock = threading.Lock()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.init()

    # ------------------------------------------------------------- plumbing
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=8000")
            conn.execute("PRAGMA temp_store=MEMORY")
            self._local.conn = conn
        return conn

    def init(self) -> None:
        with self._lock:
            conn = self._conn()
            conn.executescript(SCHEMA)
            conn.executescript(MINUTE_CLASS_VIEW)
            self._migrate(conn)
            conn.commit()

    @staticmethod
    def _migrate(conn) -> None:
        """兼容 1.0.x 旧库：补齐新增的流量分类列。"""
        additions = {
            "port_minute": [
                ("tx_lan", "INTEGER NOT NULL DEFAULT 0"),
                ("tx_wan", "INTEGER NOT NULL DEFAULT 0"),
                ("rx_lan", "INTEGER NOT NULL DEFAULT 0"),
                ("rx_wan", "INTEGER NOT NULL DEFAULT 0"),
            ],
            "conn_minute": [
                ("conns_wan", "INTEGER NOT NULL DEFAULT 0"),
                ("peers_wan", "INTEGER NOT NULL DEFAULT 0"),
                ("conns_lan", "INTEGER NOT NULL DEFAULT 0"),
                ("peers_lan", "INTEGER NOT NULL DEFAULT 0"),
            ],
        }
        for table, columns in additions.items():
            existing = {row[1] for row in conn.execute("PRAGMA table_info(%s)" % table)}
            for name, decl in columns:
                if name not in existing:
                    conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, decl))

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    # ----------------------------------------------------------------- write
    def insert_sample(
        self,
        ts: int,
        iface: str,
        rx: int,
        tx: int,
        rx_pps: float,
        tx_pps: float,
        rx_tot: int,
        tx_tot: int,
    ) -> bool:
        """写入原始采样并累加分钟聚合；同一秒重复写入会被忽略。"""
        minute_ts = ts - ts % 60
        conn = self._conn()
        cur = conn.execute(
            "INSERT OR IGNORE INTO raw (ts, iface, rx, tx, rx_pps, tx_pps, rx_tot, tx_tot)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ts, iface, int(rx), int(tx), float(rx_pps), float(tx_pps), int(rx_tot), int(tx_tot)),
        )
        if cur.rowcount != 1:
            return False
        conn.execute(
            "INSERT INTO minute (ts, iface, rx, tx, peak_rx, peak_tx, n)"
            " VALUES (?,?,?,?,?,?,1)"
            " ON CONFLICT(ts, iface) DO UPDATE SET"
            "   rx = rx + excluded.rx,"
            "   tx = tx + excluded.tx,"
            "   peak_rx = MAX(peak_rx, excluded.peak_rx),"
            "   peak_tx = MAX(peak_tx, excluded.peak_tx),"
            "   n = n + 1",
            (minute_ts, iface, int(rx), int(tx), float(rx_pps), float(tx_pps)),
        )
        conn.commit()
        return True

    def insert_ports(self, ts: int, ports: list) -> None:
        if not ports:
            return
        minute_ts = ts - ts % 60
        conn = self._conn()
        for item in ports:
            port = int(item.get("port", 0))
            if port <= 0:
                continue
            conn.execute(
                "INSERT INTO port_minute (ts, port, tx, rx, tx_lan, tx_wan, rx_lan, rx_wan, conns, peers)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(ts, port) DO UPDATE SET"
                "   tx = tx + excluded.tx,"
                "   rx = rx + excluded.rx,"
                "   tx_lan = tx_lan + excluded.tx_lan,"
                "   tx_wan = tx_wan + excluded.tx_wan,"
                "   rx_lan = rx_lan + excluded.rx_lan,"
                "   rx_wan = rx_wan + excluded.rx_wan,"
                "   conns = MAX(conns, excluded.conns),"
                "   peers = MAX(peers, excluded.peers)",
                (
                    minute_ts,
                    port,
                    int(item.get("tx_bytes", 0)),
                    int(item.get("rx_bytes", 0)),
                    int(item.get("tx_lan_bytes", 0)),
                    int(item.get("tx_wan_bytes", 0)),
                    int(item.get("rx_lan_bytes", 0)),
                    int(item.get("rx_wan_bytes", 0)),
                    int(item.get("conns", 0)),
                    int(item.get("peers", 0)),
                ),
            )
        conn.commit()

    def insert_conn(
        self,
        ts: int,
        conns: int,
        peers: int,
        conns_wan: int = 0,
        peers_wan: int = 0,
        conns_lan: int = 0,
        peers_lan: int = 0,
    ) -> None:
        minute_ts = ts - ts % 60
        conn = self._conn()
        conn.execute(
            "INSERT INTO conn_minute (ts, conns, peers, conns_wan, peers_wan, conns_lan, peers_lan)"
            " VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(ts) DO UPDATE SET"
            "   conns = MAX(conns, excluded.conns),"
            "   peers = MAX(peers, excluded.peers),"
            "   conns_wan = MAX(conns_wan, excluded.conns_wan),"
            "   peers_wan = MAX(peers_wan, excluded.peers_wan),"
            "   conns_lan = MAX(conns_lan, excluded.conns_lan),"
            "   peers_lan = MAX(peers_lan, excluded.peers_lan)",
            (
                minute_ts,
                int(conns),
                int(peers),
                int(conns_wan),
                int(peers_wan),
                int(conns_lan),
                int(peers_lan),
            ),
        )
        conn.commit()

    def insert_class(
        self, ts: int, iface: str, rx_lan: int, tx_lan: int, rx_wan: int, tx_wan: int
    ) -> None:
        minute_ts = ts - ts % 60
        conn = self._conn()
        conn.execute(
            "INSERT INTO class_minute (ts, iface, rx_lan, tx_lan, rx_wan, tx_wan)"
            " VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(ts, iface) DO UPDATE SET"
            "   rx_lan = rx_lan + excluded.rx_lan,"
            "   tx_lan = tx_lan + excluded.tx_lan,"
            "   rx_wan = rx_wan + excluded.rx_wan,"
            "   tx_wan = tx_wan + excluded.tx_wan",
            (minute_ts, iface, int(rx_lan), int(tx_lan), int(rx_wan), int(tx_wan)),
        )
        conn.commit()

    def insert_services(self, ts: int, iface: str, services: list) -> None:
        """累加服务/进程的分钟流量并更新归属描述。"""
        if not services or not iface or iface in ("all", "__all__"):
            return
        minute_ts = ts - ts % 60
        conn = self._conn()
        for item in services:
            key = str(item.get("service_key") or "")
            if not key:
                continue
            detail = {
                "uid": item.get("uid"),
                "user": item.get("user", ""),
                "cgroup": item.get("cgroup", ""),
                "process": item.get("process", ""),
                "pids": item.get("pids") or [],
                "ports": item.get("ports") or [],
            }
            conn.execute(
                "INSERT INTO service_info (service_key, label, detail, updated_at)"
                " VALUES (?,?,?,?)"
                " ON CONFLICT(service_key) DO UPDATE SET"
                "   label=excluded.label, detail=excluded.detail, updated_at=excluded.updated_at",
                (key, str(item.get("label") or ""), json.dumps(detail, ensure_ascii=False), int(ts)),
            )
            conn.execute(
                "INSERT INTO service_minute"
                " (ts, iface, service_key, tx, rx, tx_lan, tx_wan, rx_lan, rx_wan, conns)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(ts, iface, service_key) DO UPDATE SET"
                "   tx = tx + excluded.tx,"
                "   rx = rx + excluded.rx,"
                "   tx_lan = tx_lan + excluded.tx_lan,"
                "   tx_wan = tx_wan + excluded.tx_wan,"
                "   rx_lan = rx_lan + excluded.rx_lan,"
                "   rx_wan = rx_wan + excluded.rx_wan,"
                "   conns = MAX(conns, excluded.conns)",
                (
                    minute_ts,
                    iface,
                    key,
                    int(item.get("tx_bytes", 0)),
                    int(item.get("rx_bytes", 0)),
                    int(item.get("tx_lan_bytes", 0)),
                    int(item.get("tx_wan_bytes", 0)),
                    int(item.get("rx_lan_bytes", 0)),
                    int(item.get("rx_wan_bytes", 0)),
                    int(item.get("conns", 0)),
                ),
            )
        conn.commit()

    def insert_risk(self, ts: int, iface: str, score: float, level: str, detail: str) -> None:
        hour_ts = ts - ts % 3600
        conn = self._conn()
        conn.execute(
            "INSERT OR REPLACE INTO risk_hour (ts, iface, score, level, detail)"
            " VALUES (?,?,?,?,?)",
            (hour_ts, iface, float(score), level, detail),
        )
        conn.commit()

    def add_event(self, ts: int, level: str, kind: str, message: str) -> int:
        conn = self._conn()
        cur = conn.execute(
            "INSERT INTO events (ts, level, kind, message) VALUES (?,?,?,?)",
            (int(ts), level, kind, message),
        )
        conn.commit()
        return int(cur.lastrowid or 0)

    def set_iface_role(self, iface: str, role: str, ts: int | None = None) -> None:
        """记录接口角色：默认路由=wan，其余物理接口=lan。"""
        if not iface or role not in ("wan", "lan"):
            return
        conn = self._conn()
        conn.execute(
            "INSERT INTO iface_role (iface, role, updated_at) VALUES (?,?,?)"
            " ON CONFLICT(iface) DO UPDATE SET role=excluded.role, updated_at=excluded.updated_at",
            (iface, role, int(ts or time.time())),
        )
        conn.commit()

    def set_meta(self, key: str, value: str) -> None:
        conn = self._conn()
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?,?)"
            " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        conn.commit()

    def get_meta(self, key: str, default=None):
        row = self._conn().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    # -------------------------------------------------------------- bulk/demo
    def bulk_insert_minute(self, rows: list) -> None:
        """rows: [(ts, iface, rx, tx, peak_rx, peak_tx, n), ...]（演示数据导入用）"""
        conn = self._conn()
        conn.executemany(
            "INSERT INTO minute (ts, iface, rx, tx, peak_rx, peak_tx, n)"
            " VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(ts, iface) DO UPDATE SET"
            " rx=excluded.rx, tx=excluded.tx, peak_rx=excluded.peak_rx,"
            " peak_tx=excluded.peak_tx, n=excluded.n",
            rows,
        )
        conn.commit()

    def bulk_insert_class(self, rows: list) -> None:
        """rows: [(ts, iface, rx_lan, tx_lan, rx_wan, tx_wan), ...]"""
        conn = self._conn()
        conn.executemany(
            "INSERT INTO class_minute (ts, iface, rx_lan, tx_lan, rx_wan, tx_wan)"
            " VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(ts, iface) DO UPDATE SET"
            " rx_lan=excluded.rx_lan, tx_lan=excluded.tx_lan,"
            " rx_wan=excluded.rx_wan, tx_wan=excluded.tx_wan",
            rows,
        )
        conn.commit()

    def bulk_insert_port(self, rows: list) -> None:
        """rows: [(ts, port, tx, rx, tx_lan, tx_wan, rx_lan, rx_wan, conns, peers), ...]"""
        conn = self._conn()
        conn.executemany(
            "INSERT INTO port_minute (ts, port, tx, rx, tx_lan, tx_wan, rx_lan, rx_wan, conns, peers)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(ts, port) DO UPDATE SET"
            " tx=excluded.tx, rx=excluded.rx, tx_lan=excluded.tx_lan, tx_wan=excluded.tx_wan,"
            " rx_lan=excluded.rx_lan, rx_wan=excluded.rx_wan,"
            " conns=excluded.conns, peers=excluded.peers",
            rows,
        )
        conn.commit()

    def bulk_insert_conn(self, rows: list) -> None:
        """rows: [(ts, conns, peers, conns_wan, peers_wan, conns_lan, peers_lan), ...]"""
        conn = self._conn()
        conn.executemany(
            "INSERT INTO conn_minute (ts, conns, peers, conns_wan, peers_wan, conns_lan, peers_lan)"
            " VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(ts) DO UPDATE SET conns=excluded.conns, peers=excluded.peers,"
            " conns_wan=excluded.conns_wan, peers_wan=excluded.peers_wan,"
            " conns_lan=excluded.conns_lan, peers_lan=excluded.peers_lan",
            rows,
        )
        conn.commit()

    def purge_iface(self, iface: str) -> None:
        conn = self._conn()
        for table in ("raw", "minute", "class_minute", "risk_hour"):
            conn.execute("DELETE FROM %s WHERE iface=?" % table, (iface,))
        conn.commit()

    # ------------------------------------------------------------------ read
    @staticmethod
    def _iface_clause(iface: str, column: str = "iface"):
        """返回 (SQL 条件, 参数)。all 表示汇总所有已采样网卡。"""
        if str(iface or "") == ALL_IFACE:
            return "1=1", []
        return "%s=?" % column, [iface]

    def totals(self, iface: str, start: int, end: int) -> dict:
        where, wargs = self._iface_clause(iface, "m.iface")
        row = self._conn().execute(
            "SELECT COALESCE(SUM(m.rx),0) rx, COALESCE(SUM(m.tx),0) tx,"
            " COALESCE(MAX(m.peak_rx),0) peak_rx, COALESCE(MAX(m.peak_tx),0) peak_tx,"
            " COALESCE(SUM(m.rx_lan),0) rx_lan, COALESCE(SUM(m.tx_lan),0) tx_lan,"
            " COALESCE(SUM(m.rx_wan),0) rx_wan, COALESCE(SUM(m.tx_wan),0) tx_wan,"
            " COUNT(DISTINCT m.ts) n"
            " FROM minute_class m"
            " WHERE " + where + " AND m.ts>=? AND m.ts<?",
            (*wargs, int(start), int(end)),
        ).fetchone()
        rx = int(row["rx"])
        tx = int(row["tx"])
        rx_lan = int(row["rx_lan"])
        tx_lan = int(row["tx_lan"])
        rx_wan = int(row["rx_wan"])
        tx_wan = int(row["tx_wan"])
        return {
            "rx_bytes": rx,
            "tx_bytes": tx,
            "peak_rx_bps": float(row["peak_rx"]),
            "peak_tx_bps": float(row["peak_tx"]),
            "minutes": int(row["n"]),
            "rx_lan_bytes": rx_lan,
            "tx_lan_bytes": tx_lan,
            "rx_wan_bytes": rx_wan,
            "tx_wan_bytes": tx_wan,
            "rx_unclassified_bytes": max(0, rx - rx_lan - rx_wan),
            "tx_unclassified_bytes": max(0, tx - tx_lan - tx_wan),
        }

    def series(self, iface: str, start: int, end: int, bucket: int) -> list:
        bucket = max(60, int(bucket))
        where, wargs = self._iface_clause(iface, "m.iface")
        rows = self._conn().execute(
            "SELECT (m.ts/?)*? AS t, SUM(m.rx) rx, SUM(m.tx) tx,"
            " MAX(m.peak_rx) prx, MAX(m.peak_tx) ptx,"
            " SUM(m.rx_lan) rxl, SUM(m.tx_lan) txl,"
            " SUM(m.rx_wan) rxw, SUM(m.tx_wan) txw"
            " FROM minute_class m"
            " WHERE " + where + " AND m.ts>=? AND m.ts<? GROUP BY t ORDER BY t",
            (bucket, bucket, *wargs, int(start), int(end)),
        ).fetchall()
        out = []
        for r in rows:
            rx = int(r["rx"])
            tx = int(r["tx"])
            rx_lan = int(r["rxl"])
            tx_lan = int(r["txl"])
            rx_wan = int(r["rxw"])
            tx_wan = int(r["txw"])
            out.append(
                {
                    "t": int(r["t"]),
                    "rx_bytes": rx,
                    "tx_bytes": tx,
                    "peak_rx_bps": float(r["prx"]),
                    "peak_tx_bps": float(r["ptx"]),
                    "rx_lan_bytes": rx_lan,
                    "tx_lan_bytes": tx_lan,
                    "rx_wan_bytes": rx_wan,
                    "tx_wan_bytes": tx_wan,
                    "rx_unclassified_bytes": max(0, rx - rx_lan - rx_wan),
                    "tx_unclassified_bytes": max(0, tx - tx_lan - tx_wan),
                }
            )
        return out

    def daily(self, iface: str, days: int = 30, until: int | None = None) -> list:
        end = local_midnight(until) + 86400
        start = end - 86400 * max(1, int(days))
        where, wargs = self._iface_clause(iface, "m.iface")
        rows = self._conn().execute(
            "SELECT strftime('%Y-%m-%d', m.ts, 'unixepoch', 'localtime') d,"
            " SUM(m.rx) rx, SUM(m.tx) tx, MAX(m.peak_rx) prx, MAX(m.peak_tx) ptx,"
            " COUNT(DISTINCT m.ts) n,"
            " SUM(CASE WHEN CAST(strftime('%H', m.ts, 'unixepoch', 'localtime') AS INTEGER) < 6"
            "     THEN m.tx ELSE 0 END) night_tx,"
            " SUM(m.rx_lan) rxl, SUM(m.tx_lan) txl,"
            " SUM(m.rx_wan) rxw, SUM(m.tx_wan) txw"
            " FROM minute_class m"
            " WHERE " + where + " AND m.ts>=? AND m.ts<?"
            " GROUP BY d ORDER BY d",
            (*wargs, start, end),
        ).fetchall()
        out = []
        for r in rows:
            rx = int(r["rx"])
            tx = int(r["tx"])
            rx_lan = int(r["rxl"])
            tx_lan = int(r["txl"])
            rx_wan = int(r["rxw"])
            tx_wan = int(r["txw"])
            out.append(
                {
                    "day": r["d"],
                    "rx_bytes": rx,
                    "tx_bytes": tx,
                    "peak_rx_bps": float(r["prx"]),
                    "peak_tx_bps": float(r["ptx"]),
                    "minutes": int(r["n"]),
                    "night_tx_bytes": int(r["night_tx"] or 0),
                    "rx_lan_bytes": rx_lan,
                    "tx_lan_bytes": tx_lan,
                    "rx_wan_bytes": rx_wan,
                    "tx_wan_bytes": tx_wan,
                    "rx_unclassified_bytes": max(0, rx - rx_lan - rx_wan),
                    "tx_unclassified_bytes": max(0, tx - tx_lan - tx_wan),
                }
            )
        return out

    def monthly(self, iface: str, months: int = 12, until: int | None = None) -> list:
        now = time.time() if until is None else float(until)
        tm = time.localtime(now)
        year, month = tm.tm_year, tm.tm_mon
        end = local_month_start(now)
        # 往前推 months 个月
        for _ in range(max(1, int(months)) - 1):
            month -= 1
            if month <= 0:
                month = 12
                year -= 1
        start = int(time.mktime((year, month, 1, 0, 0, 0, 0, 0, -1)))
        where, wargs = self._iface_clause(iface, "m.iface")
        rows = self._conn().execute(
            "SELECT strftime('%Y-%m', m.ts, 'unixepoch', 'localtime') mo,"
            " SUM(m.rx) rx, SUM(m.tx) tx, MAX(m.peak_rx) prx, MAX(m.peak_tx) ptx, COUNT(DISTINCT m.ts) n,"
            " SUM(m.rx_lan) rxl, SUM(m.tx_lan) txl,"
            " SUM(m.rx_wan) rxw, SUM(m.tx_wan) txw"
            " FROM minute_class m"
            " WHERE " + where + " AND m.ts>=? AND m.ts<?"
            " GROUP BY mo ORDER BY mo",
            (*wargs, start, now + 86400),
        ).fetchall()
        out = []
        for r in rows:
            rx = int(r["rx"])
            tx = int(r["tx"])
            rx_lan = int(r["rxl"])
            tx_lan = int(r["txl"])
            rx_wan = int(r["rxw"])
            tx_wan = int(r["txw"])
            out.append(
                {
                    "month": r["mo"],
                    "rx_bytes": rx,
                    "tx_bytes": tx,
                    "peak_rx_bps": float(r["prx"]),
                    "peak_tx_bps": float(r["ptx"]),
                    "minutes": int(r["n"]),
                    "rx_lan_bytes": rx_lan,
                    "tx_lan_bytes": tx_lan,
                    "rx_wan_bytes": rx_wan,
                    "tx_wan_bytes": tx_wan,
                    "rx_unclassified_bytes": max(0, rx - rx_lan - rx_wan),
                    "tx_unclassified_bytes": max(0, tx - tx_lan - tx_wan),
                }
            )
        return out

    def ports_range(self, start: int, end: int, limit: int = 60) -> list:
        rows = self._conn().execute(
            "SELECT port, SUM(tx) tx, SUM(rx) rx, SUM(tx_lan) txl, SUM(tx_wan) txw,"
            " SUM(rx_lan) rxl, SUM(rx_wan) rxw, MAX(conns) conns, MAX(peers) peers,"
            " MAX(tx) peak_tx_min"
            " FROM port_minute WHERE ts>=? AND ts<? GROUP BY port"
            " ORDER BY tx DESC LIMIT ?",
            (int(start), int(end), int(limit)),
        ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "port": int(r["port"]),
                    "tx_bytes": int(r["tx"]),
                    "rx_bytes": int(r["rx"]),
                    "tx_lan_bytes": int(r["txl"]),
                    "tx_wan_bytes": int(r["txw"]),
                    "rx_lan_bytes": int(r["rxl"]),
                    "rx_wan_bytes": int(r["rxw"]),
                    "conns": int(r["conns"]),
                    "peers": int(r["peers"]),
                    "peak_tx_bps": float(r["peak_tx_min"] or 0) / 60.0,
                }
            )
        return out

    def port_range(self, port: int, start: int, end: int) -> dict:
        """单个端口在区间内的精确统计（不受 Top N 限制）。"""
        conn = self._conn()
        row = conn.execute(
            "SELECT SUM(tx) tx, SUM(rx) rx, SUM(tx_lan) txl, SUM(tx_wan) txw,"
            " SUM(rx_lan) rxl, SUM(rx_wan) rxw, MAX(conns) conns, MAX(peers) peers,"
            " MAX(tx) peak_tx_min, MIN(ts) first, MAX(ts) last, COUNT(*) minutes"
            " FROM port_minute WHERE port=? AND ts>=? AND ts<?",
            (int(port), int(start), int(end)),
        ).fetchone()
        if not row or row["minutes"] in (None, 0):
            return {"port": int(port), "found": False, "start": int(start), "end": int(end)}
        total = conn.execute(
            "SELECT COALESCE(SUM(tx),0) tx, COALESCE(SUM(rx),0) rx"
            " FROM port_minute WHERE ts>=? AND ts<?",
            (int(start), int(end)),
        ).fetchone()
        tx = int(row["tx"] or 0)
        rx = int(row["rx"] or 0)
        total_tx = int(total["tx"] or 0)
        return {
            "port": int(port),
            "found": True,
            "start": int(start),
            "end": int(end),
            "tx_bytes": tx,
            "rx_bytes": rx,
            "tx_lan_bytes": int(row["txl"] or 0),
            "tx_wan_bytes": int(row["txw"] or 0),
            "rx_lan_bytes": int(row["rxl"] or 0),
            "rx_wan_bytes": int(row["rxw"] or 0),
            "tx_unclassified_bytes": max(0, tx - int(row["txl"] or 0) - int(row["txw"] or 0)),
            "rx_unclassified_bytes": max(0, rx - int(row["rxl"] or 0) - int(row["rxw"] or 0)),
            "conns": int(row["conns"] or 0),
            "peers": int(row["peers"] or 0),
            "peak_tx_bps": float(row["peak_tx_min"] or 0) / 60.0,
            "minutes": int(row["minutes"] or 0),
            "first_ts": int(row["first"] or 0),
            "last_ts": int(row["last"] or 0),
            "share_of_port_tx": (float(tx) / total_tx) if total_tx > 0 else 0.0,
        }

    def port_series(self, port: int, start: int, end: int, bucket: int) -> list:
        bucket = max(60, int(bucket))
        rows = self._conn().execute(
            "SELECT (ts/?)*? AS t, SUM(tx) tx, SUM(rx) rx,"
            " SUM(tx_lan) txl, SUM(tx_wan) txw, SUM(rx_lan) rxl, SUM(rx_wan) rxw,"
            " MAX(conns) conns, MAX(peers) peers"
            " FROM port_minute WHERE port=? AND ts>=? AND ts<? GROUP BY t ORDER BY t",
            (bucket, bucket, int(port), int(start), int(end)),
        ).fetchall()
        return [
            {
                "t": int(r["t"]),
                "tx_bytes": int(r["tx"]),
                "rx_bytes": int(r["rx"]),
                "tx_lan_bytes": int(r["txl"]),
                "tx_wan_bytes": int(r["txw"]),
                "rx_lan_bytes": int(r["rxl"]),
                "rx_wan_bytes": int(r["rxw"]),
                "conns": int(r["conns"]),
                "peers": int(r["peers"]),
            }
            for r in rows
        ]

    def service_totals(self, iface: str, start: int, end: int, limit: int = 40) -> list:
        """按服务汇总区间流量，附最近一次归属信息。"""
        where, wargs = self._iface_clause(iface, "s.iface")
        rows = self._conn().execute(
            "SELECT s.service_key, SUM(s.tx) tx, SUM(s.rx) rx,"
            " SUM(s.tx_lan) txl, SUM(s.tx_wan) txw,"
            " SUM(s.rx_lan) rxl, SUM(s.rx_wan) rxw,"
            " MAX(s.conns) conns, MAX(s.ts) last_ts,"
            " i.label, i.detail"
            " FROM service_minute s"
            " LEFT JOIN service_info i ON i.service_key = s.service_key"
            " WHERE " + where + " AND s.ts>=? AND s.ts<?"
            " GROUP BY s.service_key ORDER BY tx DESC LIMIT ?",
            (*wargs, int(start), int(end), int(limit)),
        ).fetchall()
        out = []
        for r in rows:
            try:
                detail = json.loads(r["detail"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            out.append(
                {
                    "service_key": r["service_key"],
                    "label": r["label"] or "未归属",
                    "uid": detail.get("uid"),
                    "user": detail.get("user", ""),
                    "cgroup": detail.get("cgroup", ""),
                    "process": detail.get("process", ""),
                    "pids": detail.get("pids") or [],
                    "ports": detail.get("ports") or [],
                    "tx_bytes": int(r["tx"] or 0),
                    "rx_bytes": int(r["rx"] or 0),
                    "tx_lan_bytes": int(r["txl"] or 0),
                    "tx_wan_bytes": int(r["txw"] or 0),
                    "rx_lan_bytes": int(r["rxl"] or 0),
                    "rx_wan_bytes": int(r["rxw"] or 0),
                    "conns": int(r["conns"] or 0),
                    "last_ts": int(r["last_ts"] or 0),
                }
            )
        return out

    def service_traffic(self, iface: str, start: int, end: int) -> dict:
        """区间内已归因到服务的字节合计，用于计算归因覆盖率。"""
        where, wargs = self._iface_clause(iface, "iface")
        row = self._conn().execute(
            "SELECT COALESCE(SUM(tx),0) tx, COALESCE(SUM(rx),0) rx"
            " FROM service_minute WHERE " + where + " AND ts>=? AND ts<?",
            (*wargs, int(start), int(end)),
        ).fetchone()
        return {"tx_bytes": int(row["tx"] or 0), "rx_bytes": int(row["rx"] or 0)}

    def recent_samples(self, iface: str, limit: int = 180) -> list:
        where, wargs = self._iface_clause(iface, "iface")
        rows = self._conn().execute(
            "SELECT ts, SUM(rx) rx, SUM(tx) tx, SUM(rx_pps) rx_pps, SUM(tx_pps) tx_pps"
            " FROM raw WHERE " + where + " GROUP BY ts ORDER BY ts DESC LIMIT ?",
            (*wargs, int(limit)),
        ).fetchall()
        out = [
            {
                "ts": int(r["ts"]),
                "rx_bps": float(r["rx"]),
                "tx_bps": float(r["tx"]),
                "rx_pps": float(r["rx_pps"]),
                "tx_pps": float(r["tx_pps"]),
            }
            for r in rows
        ]
        out.reverse()
        return out

    def risk_stats(self, iface: str, now: int | None = None, sustained_bps: float = 0.0) -> dict:
        now = int(time.time()) if now is None else int(now)
        today = local_midnight(now)
        month = local_month_start(now)
        week = now - 7 * 86400
        month30 = now - 30 * 86400
        conn = self._conn()
        where, wargs = self._iface_clause(iface)

        def one(sql, args):
            row = conn.execute(sql, args).fetchone()
            return row

        today_row = one(
            "SELECT COALESCE(SUM(rx),0) rx, COALESCE(SUM(tx),0) tx,"
            " COALESCE(MAX(peak_tx),0) ptx FROM minute WHERE " + where + " AND ts>=?",
            (*wargs, today),
        )
        month_row = one(
            "SELECT COALESCE(SUM(rx),0) rx, COALESCE(SUM(tx),0) tx FROM minute"
            " WHERE " + where + " AND ts>=?",
            (*wargs, month),
        )
        last30_row = one(
            "SELECT COALESCE(SUM(rx),0) rx, COALESCE(SUM(tx),0) tx,"
            " COUNT(DISTINCT strftime('%Y-%m-%d', ts, 'unixepoch', 'localtime')) days"
            " FROM minute WHERE " + where + " AND ts>=?",
            (*wargs, month30),
        )
        week_row = one(
            "SELECT COALESCE(SUM(rx),0) rx, COALESCE(SUM(tx),0) tx, COUNT(DISTINCT ts) n"
            " FROM minute WHERE " + where + " AND ts>=?",
            (*wargs, week),
        )
        sustained_row = one(
            "SELECT COUNT(*) c FROM (SELECT ts FROM minute WHERE " + where
            + " AND ts>=? GROUP BY ts HAVING SUM(tx) >= ? * 60.0)",
            (*wargs, week, float(sustained_bps)),
        )
        night_row = one(
            "SELECT COALESCE(SUM(CASE WHEN CAST(strftime('%H', ts, 'unixepoch', 'localtime')"
            " AS INTEGER) < 6 THEN tx ELSE 0 END),0) night_tx,"
            " COALESCE(SUM(tx),0) tx FROM minute WHERE " + where + " AND ts>=?",
            (*wargs, week),
        )
        wan_today_row = one(
            "SELECT COALESCE(SUM(rx_wan),0) rx, COALESCE(SUM(tx_wan),0) tx"
            " FROM minute_class WHERE " + where + " AND ts>=?",
            (*wargs, today),
        )
        wan_month_row = one(
            "SELECT COALESCE(SUM(rx_wan),0) rx, COALESCE(SUM(tx_wan),0) tx"
            " FROM minute_class WHERE " + where + " AND ts>=?",
            (*wargs, month),
        )
        wan_30_row = one(
            "SELECT COALESCE(SUM(rx_wan),0) rx, COALESCE(SUM(tx_wan),0) tx,"
            " COUNT(DISTINCT strftime('%Y-%m-%d', ts, 'unixepoch', 'localtime')) days"
            " FROM minute_class WHERE " + where + " AND ts>=?",
            (*wargs, month30),
        )
        attr_week_row = one(
            "SELECT COALESCE(SUM(rx_wan),0) rx, COALESCE(SUM(tx_wan),0) tx,"
            " COALESCE(SUM(rx_lan),0) rxl, COALESCE(SUM(tx_lan),0) txl, COUNT(DISTINCT ts) n"
            " FROM minute_class WHERE " + where + " AND ts>=?",
            (*wargs, week),
        )
        raw_class_week_row = one(
            "SELECT COALESCE(SUM(rx_wan),0) rx, COALESCE(SUM(tx_wan),0) tx,"
            " COALESCE(SUM(rx_lan),0) rxl, COALESCE(SUM(tx_lan),0) txl, COUNT(DISTINCT ts) n"
            " FROM class_minute WHERE " + where + " AND ts>=?",
            (*wargs, week),
        )
        wan_sustained_row = one(
            "SELECT COUNT(*) c FROM (SELECT ts FROM minute_class WHERE " + where
            + " AND ts>=? GROUP BY ts HAVING SUM(tx_wan) >= ? * 60.0)",
            (*wargs, week, float(sustained_bps)),
        )
        wan_night_row = one(
            "SELECT COALESCE(SUM(CASE WHEN CAST(strftime('%H', ts, 'unixepoch', 'localtime')"
            " AS INTEGER) < 6 THEN tx_wan ELSE 0 END),0) night_tx,"
            " COALESCE(SUM(tx_wan),0) tx FROM minute_class WHERE " + where + " AND ts>=?",
            (*wargs, week),
        )
        class_total_row = one(
            "SELECT COUNT(DISTINCT ts) n FROM class_minute WHERE " + where,
            wargs,
        )

        total_row = one(
            "SELECT COUNT(DISTINCT ts) n, MIN(ts) first, MAX(ts) last FROM minute WHERE " + where,
            wargs,
        )

        # 95 分位并发连接/对端数（近 7 天）
        conn_total = one(
            "SELECT COUNT(*) n FROM conn_minute WHERE ts>=?", (week,)
        )["n"]
        conns_p95 = 0
        peers_p95 = 0
        conns_wan_p95 = 0
        peers_wan_p95 = 0
        if conn_total:
            offset = max(0, int(conn_total) - 1 - int(int(conn_total) * 0.05))
            row = conn.execute(
                "SELECT conns, peers, conns_wan, peers_wan FROM conn_minute WHERE ts>=?"
                " ORDER BY conns ASC LIMIT 1 OFFSET ?",
                (week, offset),
            ).fetchone()
            if row:
                conns_p95 = int(row["conns"])
                peers_p95 = int(row["peers"])
                conns_wan_p95 = int(row["conns_wan"] or 0)
                peers_wan_p95 = int(row["peers_wan"] or 0)
            row_wan = conn.execute(
                "SELECT conns_wan, peers_wan FROM conn_minute WHERE ts>=?"
                " ORDER BY conns_wan ASC LIMIT 1 OFFSET ?",
                (week, offset),
            ).fetchone()
            if row_wan:
                conns_wan_p95 = int(row_wan["conns_wan"] or 0)
                peers_wan_p95 = int(row_wan["peers_wan"] or 0)

        return {
            "now": now,
            "today": {
                "rx_bytes": int(today_row["rx"]),
                "tx_bytes": int(today_row["tx"]),
                "peak_tx_bps": float(today_row["ptx"]),
                "seconds": max(1, now - today),
            },
            "month": {
                "rx_bytes": int(month_row["rx"]),
                "tx_bytes": int(month_row["tx"]),
                "seconds": max(1, now - month),
            },
            "last30": {
                "rx_bytes": int(last30_row["rx"]),
                "tx_bytes": int(last30_row["tx"]),
                "days": int(last30_row["days"] or 0),
            },
            "last7": {
                "rx_bytes": int(week_row["rx"]),
                "tx_bytes": int(week_row["tx"]),
                "minutes": int(week_row["n"] or 0),
                "sustained_minutes": int(sustained_row["c"] or 0),
                "night_tx_bytes": int(night_row["night_tx"] or 0),
                "night_tx_total": int(night_row["tx"] or 0),
            },
            "conns_p95": conns_p95,
            "peers_p95": peers_p95,
            "conns_wan_p95": conns_wan_p95,
            "peers_wan_p95": peers_wan_p95,
            "wan": {
                "today": {
                    "rx_bytes": int(wan_today_row["rx"]),
                    "tx_bytes": int(wan_today_row["tx"]),
                },
                "month": {
                    "rx_bytes": int(wan_month_row["rx"]),
                    "tx_bytes": int(wan_month_row["tx"]),
                },
                "last30": {
                    "rx_bytes": int(wan_30_row["rx"]),
                    "tx_bytes": int(wan_30_row["tx"]),
                    "days": int(wan_30_row["days"] or 0),
                },
                "last7": {
                    "rx_bytes": int(attr_week_row["rx"]),
                    "tx_bytes": int(attr_week_row["tx"]),
                    "rx_lan_bytes": int(attr_week_row["rxl"]),
                    "tx_lan_bytes": int(attr_week_row["txl"]),
                    "minutes": int(attr_week_row["n"] or 0),
                    "sustained_minutes": int(wan_sustained_row["c"] or 0),
                    "night_tx_bytes": int(wan_night_row["night_tx"] or 0),
                    "night_tx_total": int(wan_night_row["tx"] or 0),
                },
            },
            "class_coverage": max(
                float(raw_class_week_row["n"] or 0) / float(week_row["n"] or 1)
                if week_row["n"]
                else 0.0,
                (
                    float(
                        int(attr_week_row["rxl"])
                        + int(attr_week_row["txl"])
                        + int(attr_week_row["rx"])
                        + int(attr_week_row["tx"])
                    )
                    / float(int(week_row["rx"]) + int(week_row["tx"]))
                    if (int(week_row["rx"]) + int(week_row["tx"])) > 0
                    else 0.0
                ),
            ),
            "classified_share": (
                float(
                    int(attr_week_row["rxl"])
                    + int(attr_week_row["txl"])
                    + int(attr_week_row["rx"])
                    + int(attr_week_row["tx"])
                )
                / float(int(week_row["rx"]) + int(week_row["tx"]))
                if (int(week_row["rx"]) + int(week_row["tx"])) > 0
                else 0.0
            ),
            "upload_classified_share": (
                float(int(attr_week_row["txl"]) + int(attr_week_row["tx"]))
                / float(int(week_row["tx"]))
                if int(week_row["tx"]) > 0
                else 0.0
            ),
            "download_classified_share": (
                float(int(attr_week_row["rxl"]) + int(attr_week_row["rx"]))
                / float(int(week_row["rx"]))
                if int(week_row["rx"]) > 0
                else 0.0
            ),
            "measured_classified_share": (
                float(
                    int(raw_class_week_row["rxl"])
                    + int(raw_class_week_row["txl"])
                    + int(raw_class_week_row["rx"])
                    + int(raw_class_week_row["tx"])
                )
                / float(int(week_row["rx"]) + int(week_row["tx"]))
                if (int(week_row["rx"]) + int(week_row["tx"])) > 0
                else 0.0
            ),
            "sample_minutes_total": int(total_row["n"] or 0),
            "class_minutes_total": int(class_total_row["n"] or 0),
            "first_sample_ts": int(total_row["first"] or 0),
            "last_sample_ts": int(total_row["last"] or 0),
        }

    def risk_history(self, iface: str, hours: int = 72) -> list:
        since = int(time.time()) - int(hours) * 3600
        if str(iface or "") == ALL_IFACE:
            rows = self._conn().execute(
                "SELECT ts, MAX(score) score, level FROM risk_hour WHERE ts>=?"
                " GROUP BY ts ORDER BY ts",
                (since,),
            ).fetchall()
        else:
            rows = self._conn().execute(
                "SELECT ts, score, level FROM risk_hour WHERE iface=? AND ts>=? ORDER BY ts",
                (iface, since),
            ).fetchall()
        return [
            {"ts": int(r["ts"]), "score": float(r["score"]), "level": r["level"]} for r in rows
        ]

    def events(self, limit: int = 100) -> list:
        rows = self._conn().execute(
            "SELECT id, ts, level, kind, message FROM events ORDER BY ts DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------ maintenance
    def housekeeping(self, now: int | None = None, cfg: dict | None = None) -> dict:
        now = int(time.time()) if now is None else int(now)
        cfg = cfg or {}
        raw_cut = now - int(cfg.get("raw_retention_days", 3)) * 86400
        minute_cut = now - int(cfg.get("minute_retention_days", 400)) * 86400
        port_cut = now - int(cfg.get("port_retention_days", 7)) * 86400
        conn_cut = now - int(cfg.get("conn_retention_days", 60)) * 86400
        risk_cut = minute_cut
        conn = self._conn()
        deleted = {}
        for name, sql, args in (
            ("raw", "DELETE FROM raw WHERE ts < ?", (raw_cut,)),
            ("minute", "DELETE FROM minute WHERE ts < ?", (minute_cut,)),
            ("port_minute", "DELETE FROM port_minute WHERE ts < ?", (port_cut,)),
            ("service_minute", "DELETE FROM service_minute WHERE ts < ?", (port_cut,)),
            ("class_minute", "DELETE FROM class_minute WHERE ts < ?", (minute_cut,)),
            ("conn_minute", "DELETE FROM conn_minute WHERE ts < ?", (conn_cut,)),
            ("risk_hour", "DELETE FROM risk_hour WHERE ts < ?", (risk_cut,)),
        ):
            cur = conn.execute(sql, args)
            deleted[name] = cur.rowcount
        conn.commit()
        # 限制 WAL 体积
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.DatabaseError:
            pass
        return deleted

    def stats(self) -> dict:
        try:
            size = os.path.getsize(self.path)
        except OSError:
            size = 0
        wal = 0
        for suffix in ("-wal", "-shm"):
            try:
                wal += os.path.getsize(self.path + suffix)
            except OSError:
                pass
        row = self._conn().execute("SELECT COUNT(*) n FROM minute").fetchone()
        class_row = self._conn().execute("SELECT COUNT(*) n FROM class_minute").fetchone()
        return {
            "db_bytes": size,
            "wal_bytes": wal,
            "minute_rows": int(row["n"]),
            "class_rows": int(class_row["n"]),
        }
