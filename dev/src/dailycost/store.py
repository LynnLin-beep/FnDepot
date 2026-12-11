"""日摊 · SQLite 存储层。

一张 ``items`` 表存物品，一张 ``settings`` 表存偏好。所有写入都在事务里，
读取每次使用独立连接（WAL 模式下并发读不会阻塞写），因此可以安全地
跑在 ``ThreadingHTTPServer`` 后面。
"""

from __future__ import annotations

import copy
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import calc

SCHEMA_VERSION = 2

ITEM_COLUMNS = (
    "id",
    "name",
    "category",
    "subcategory",
    "purchase_date",
    "price",
    "residual",
    "life_value",
    "life_unit",
    "payback_mode",
    "alt_daily_cost",
    "other_daily_cost",
    "electricity_enabled",
    "power_w",
    "hours_per_day",
    "days_per_week",
    "standby_w",
    "electricity_price",
    "electricity_start_time",
    "note",
    "archived",
    "is_demo",
    "created_at",
    "updated_at",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    category            TEXT NOT NULL DEFAULT 'other',
    subcategory         TEXT NOT NULL DEFAULT '',
    purchase_date       TEXT NOT NULL,
    price               REAL NOT NULL DEFAULT 0,
    residual            REAL NOT NULL DEFAULT 0,
    life_value          REAL NOT NULL DEFAULT 1,
    life_unit           TEXT NOT NULL DEFAULT 'day',
    payback_mode        TEXT NOT NULL DEFAULT 'usage',
    alt_daily_cost      REAL NOT NULL DEFAULT 0,
    other_daily_cost    REAL NOT NULL DEFAULT 0,
    electricity_enabled INTEGER NOT NULL DEFAULT 0,
    power_w             REAL NOT NULL DEFAULT 0,
    hours_per_day       REAL NOT NULL DEFAULT 0,
    days_per_week       REAL NOT NULL DEFAULT 7,
    standby_w           REAL NOT NULL DEFAULT 0,
    electricity_price   REAL,
    electricity_start_time TEXT,
    note                TEXT NOT NULL DEFAULT '',
    archived            INTEGER NOT NULL DEFAULT 0,
    is_demo             INTEGER NOT NULL DEFAULT 0,
    created_at          INTEGER NOT NULL,
    updated_at          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_archived ON items(archived);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _now() -> int:
    return int(time.time())


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


class Store:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if self.path.parent and str(self.path.parent) not in ("", "."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ------------------------------------------------------------------ 基础
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 8000")
        return conn

    @contextmanager
    def _write(self) -> Iterable[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def _read(self) -> Iterable[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.executescript(_SCHEMA)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(items)")}
            migrations = {
                "subcategory": "TEXT NOT NULL DEFAULT ''",
                "electricity_start_time": "TEXT",
            }
            for name, ddl in migrations.items():
                if name not in columns:
                    conn.execute("ALTER TABLE items ADD COLUMN %s %s" % (name, ddl))
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
                conn.execute("PRAGMA user_version = %d" % SCHEMA_VERSION)
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------ 行转换
    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "category": row["category"],
            "subcategory": row["subcategory"],
            "purchase_date": row["purchase_date"],
            "price": row["price"],
            "residual": row["residual"],
            "life_value": row["life_value"],
            "life_unit": row["life_unit"],
            "payback_mode": row["payback_mode"],
            "alt_daily_cost": row["alt_daily_cost"],
            "other_daily_cost": row["other_daily_cost"],
            "note": row["note"],
            "archived": bool(row["archived"]),
            "is_demo": bool(row["is_demo"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "electricity": {
                "enabled": bool(row["electricity_enabled"]),
                "power_w": row["power_w"],
                "hours_per_day": row["hours_per_day"],
                "days_per_week": row["days_per_week"],
                "standby_w": row["standby_w"],
                "price": row["electricity_price"],
                "start_time": row["electricity_start_time"],
            },
        }

    @staticmethod
    def _item_to_params(item: Dict[str, Any], item_id: str, created_at: int, updated_at: int, is_demo: bool) -> Dict[str, Any]:
        elec = item.get("electricity") or {}
        return {
            "id": item_id,
            "name": item["name"],
            "category": item["category"],
            "subcategory": item.get("subcategory") or "",
            "purchase_date": item["purchase_date"],
            "price": item["price"],
            "residual": item["residual"],
            "life_value": item["life_value"],
            "life_unit": item["life_unit"],
            "payback_mode": item["payback_mode"],
            "alt_daily_cost": item["alt_daily_cost"],
            "other_daily_cost": item["other_daily_cost"],
            "electricity_enabled": 1 if elec.get("enabled") else 0,
            "power_w": float(elec.get("power_w") or 0),
            "hours_per_day": float(elec.get("hours_per_day") or 0),
            "days_per_week": float(elec.get("days_per_week") if elec.get("days_per_week") is not None else 7),
            "standby_w": float(elec.get("standby_w") or 0),
            "electricity_price": elec.get("price"),
            "electricity_start_time": elec.get("start_time"),
            "note": item.get("note") or "",
            "archived": 1 if item.get("archived") else 0,
            "is_demo": 1 if is_demo else 0,
            "created_at": created_at,
            "updated_at": updated_at,
        }

    # ------------------------------------------------------------------ CRUD
    def list_items(self, include_archived: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM items"
        if not include_archived:
            sql += " WHERE archived = 0"
        sql += " ORDER BY created_at DESC"
        with self._read() as conn:
            return [self._row_to_item(row) for row in conn.execute(sql)]

    def get_item(self, item_id: str) -> Optional[Dict[str, Any]]:
        with self._read() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return self._row_to_item(row) if row else None

    def create_item(self, payload: Dict[str, Any], *, is_demo: bool = False) -> Dict[str, Any]:
        normalized = calc.normalize_item(payload, self.get_settings())
        item_id = str(payload.get("id") or uuid.uuid4().hex)
        now = _now()
        params = self._item_to_params(normalized, item_id, now, now, is_demo)
        columns = ", ".join(params.keys())
        placeholders = ", ".join(["?"] * len(params))
        with self._write() as conn:
            conn.execute(
                "INSERT INTO items (%s) VALUES (%s)" % (columns, placeholders),
                tuple(params.values()),
            )
        self._register_subcategory(normalized["category"], normalized.get("subcategory", ""))
        created = self.get_item(item_id)
        assert created is not None
        return created

    def update_item(self, item_id: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        current = self.get_item(item_id)
        if current is None:
            return None
        merged = dict(current)
        for key, value in payload.items():
            if key == "electricity" and isinstance(value, dict):
                current_elec = dict(current.get("electricity") or {})
                current_elec.update(value)
                merged["electricity"] = current_elec
            elif key in {"id", "created_at", "updated_at", "is_demo"}:
                continue
            else:
                merged[key] = value
        normalized = calc.normalize_item(merged, self.get_settings())
        params = self._item_to_params(
            normalized,
            item_id,
            int(current.get("created_at") or _now()),
            _now(),
            bool(current.get("is_demo")),
        )
        assignments = ", ".join("%s = ?" % key for key in params if key != "id")
        values = tuple(value for key, value in params.items() if key != "id")
        with self._write() as conn:
            conn.execute("UPDATE items SET %s WHERE id = ?" % assignments, values + (item_id,))
        self._register_subcategory(normalized["category"], normalized.get("subcategory", ""))
        return self.get_item(item_id)

    def delete_item(self, item_id: str) -> bool:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        return cursor.rowcount > 0

    def set_archived(self, item_id: str, archived: bool) -> Optional[Dict[str, Any]]:
        with self._write() as conn:
            conn.execute(
                "UPDATE items SET archived = ?, updated_at = ? WHERE id = ?",
                (1 if archived else 0, _now(), item_id),
            )
        return self.get_item(item_id)

    def count(self) -> int:
        with self._read() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0])

    # ------------------------------------------------------------------ 设置
    def get_settings(self) -> Dict[str, Any]:
        settings = dict(calc.DEFAULT_SETTINGS)
        with self._read() as conn:
            for row in conn.execute("SELECT key, value FROM settings"):
                try:
                    settings[row["key"]] = json.loads(row["value"])
                except (TypeError, ValueError):
                    settings[row["key"]] = row["value"]
        return self._sanitize_settings(settings)

    @staticmethod
    def _sanitize_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
        clean = copy.deepcopy(calc.DEFAULT_SETTINGS)
        clean.update({k: v for k, v in settings.items() if k in calc.DEFAULT_SETTINGS})
        price = calc.to_float(clean.get("electricity_price"), 0.6)
        clean["electricity_price"] = round(calc.clamp(price, 0.0, 100.0), 4)
        if clean.get("payback_mode") not in calc.PAYBACK_MODES:
            clean["payback_mode"] = "usage"
        if clean.get("currency") not in ("CNY",):
            clean["currency"] = "CNY"
        try:
            clean["tariff"] = calc.normalize_tariff(clean.get("tariff"))
        except calc.ValidationError:
            clean["tariff"] = calc.default_tariff()
        try:
            clean["tags"] = calc.normalize_tags(clean.get("tags"))
        except calc.ValidationError:
            clean["tags"] = calc.default_tags()
        return clean

    def update_settings(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {k: v for k, v in (patch or {}).items() if k in calc.DEFAULT_SETTINGS}
        if "electricity_price" in allowed:
            price = calc.to_float(allowed["electricity_price"], -1)
            if price < 0 or price > 100:
                raise calc.ValidationError({"electricity_price": "电价需在 0–100 元/度之间"})
            allowed["electricity_price"] = round(price, 4)
        if "payback_mode" in allowed and allowed["payback_mode"] not in calc.PAYBACK_MODES:
            raise calc.ValidationError({"payback_mode": "未知的回本口径"})
        if "tariff" in allowed:
            allowed["tariff"] = calc.normalize_tariff(allowed["tariff"])
        if "tags" in allowed:
            allowed["tags"] = calc.normalize_tags(allowed["tags"])
        with self._write() as conn:
            for key, value in allowed.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
        return self.get_settings()

    def _register_subcategory(self, category: str, subcategory: str) -> None:
        """把用户新输入的二级标签自动加入标签库。"""
        name = (subcategory or "").strip()
        if not name:
            return
        settings = self.get_settings()
        tags = settings.get("tags") or []
        for tag in tags:
            if tag.get("key") != category:
                continue
            children = tag.setdefault("children", [])
            if name not in children:
                children.append(name)
                self.update_settings({"tags": tags})
            return

    # ------------------------------------------------------------------ 导入导出
    def export_data(self) -> Dict[str, Any]:
        return {
            "app": calc.APP_ID,
            "app_name": calc.APP_NAME,
            "schema": SCHEMA_VERSION,
            "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "settings": self.get_settings(),
            "items": self.list_items(include_archived=True),
        }

    def import_data(self, data: Dict[str, Any], mode: str = "merge") -> Dict[str, int]:
        """导入备份。``mode=merge`` 按 id 覆盖或新增，``mode=replace`` 先清空。"""
        if not isinstance(data, dict):
            raise calc.ValidationError({"file": "备份文件格式不正确"})
        items = data.get("items")
        if not isinstance(items, list):
            raise calc.ValidationError({"file": "备份文件里没有 items 列表"})
        settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
        if mode not in ("merge", "replace"):
            raise calc.ValidationError({"mode": "未知的导入方式"})

        base_settings = self.get_settings()
        if isinstance(settings.get("tags"), list):
            base_settings = {**base_settings, "tags": settings["tags"]}
        normalized: List[Dict[str, Any]] = []
        errors: Dict[str, str] = {}
        for index, raw in enumerate(items):
            try:
                normalized.append(calc.normalize_item(raw, base_settings))
            except calc.ValidationError as exc:
                label = str(raw.get("name") or "第 %d 条" % (index + 1)) if isinstance(raw, dict) else "第 %d 条" % (index + 1)
                errors[label] = "；".join(exc.fields.values())
            except Exception as exc:  # noqa: BLE001 - 导入面向用户，错误要落到具体条目
                errors["第 %d 条" % (index + 1)] = str(exc)
        if errors:
            raise calc.ValidationError(errors, "有 %d 条数据无法导入" % len(errors))

        now = _now()
        with self._write() as conn:
            if mode == "replace":
                conn.execute("DELETE FROM items")
            for index, raw in enumerate(items):
                item = normalized[index]
                existing = conn.execute("SELECT id, created_at, is_demo FROM items WHERE id = ?", (raw.get("id"),)).fetchone() if raw.get("id") else None
                item_id = str(raw.get("id") or uuid.uuid4().hex)
                created_at = int(existing["created_at"]) if existing else now
                is_demo = bool(existing["is_demo"]) if existing else _bool(raw.get("is_demo"))
                params = self._item_to_params(item, item_id, created_at, now, is_demo)
                columns = ", ".join(params.keys())
                placeholders = ", ".join(["?"] * len(params))
                conn.execute(
                    "INSERT INTO items (%s) VALUES (%s) "
                    "ON CONFLICT(id) DO UPDATE SET %s"
                    % (
                        columns,
                        placeholders,
                        ", ".join("%s = excluded.%s" % (key, key) for key in params if key != "id"),
                    ),
                    tuple(params.values()),
                )
            if settings:
                clean = self._sanitize_settings({**self.get_settings(), **settings})
                for key, value in clean.items():
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (key, json.dumps(value, ensure_ascii=False)),
                    )
        for item in normalized:
            self._register_subcategory(item.get("category", ""), item.get("subcategory", ""))
        return {"imported": len(normalized), "mode": mode}

    # ------------------------------------------------------------------ 示例 / 重置
    def seed_demo(self, today: Optional[date] = None) -> int:
        """写入一组示例数据。已有示例数据时先清掉旧的，避免重复堆叠。"""
        self.remove_demo()
        items = calc.demo_items(today)
        now = _now()
        with self._write() as conn:
            for item in items:
                item_id = uuid.uuid4().hex
                params = self._item_to_params(item, item_id, now, now, True)
                columns = ", ".join(params.keys())
                placeholders = ", ".join(["?"] * len(params))
                conn.execute(
                    "INSERT INTO items (%s) VALUES (%s)" % (columns, placeholders),
                    tuple(params.values()),
                )
        return len(items)

    def remove_demo(self) -> int:
        with self._write() as conn:
            cursor = conn.execute("DELETE FROM items WHERE is_demo = 1")
        return cursor.rowcount

    def reset(self) -> None:
        with self._write() as conn:
            conn.execute("DELETE FROM items")
            conn.execute("DELETE FROM settings")
