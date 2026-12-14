"""配置读写。

配置以 JSON 保存在数据目录下：
  - fnOS 安装运行：$TRIM_PKGVAR/config.json
  - 手动运行：$NETMETER_DATA_DIR/config.json 或 ~/.local/share/netmeter/config.json
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import threading
from pathlib import Path

DEFAULT_PORT = 18473
TOKEN_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*[0-9]).{6,}$")


def valid_access_token(token: str) -> bool:
    """访问令牌：至少 6 位，且同时包含字母和数字。"""
    return bool(TOKEN_RE.match(str(token or "")))


DEFAULT_CONFIG = {
    "iface": "auto",
    "sample_interval": 5,
    "bind": "0.0.0.0",
    "port": DEFAULT_PORT,
    "ports_enabled": True,
    "exclude_iface_prefixes": [
        "lo",
        "docker",
        "br-",
        "veth",
        "virbr",
        "vnet",
        "tun",
        "tap",
        "ifb",
        "dummy",
    ],
    "raw_retention_days": 3,
    "minute_retention_days": 400,
    "port_retention_days": 7,
    "conn_retention_days": 60,
    "risk": {
        "level_watch": 25,
        "level_high": 50,
        "level_critical": 72,
        "sustained_tx_mbps": 8.0,
        "thresholds": {
            "uplink_ratio": [0.35, 0.55, 0.70],
            "daily_upload_gb": [30, 80, 150],
            "monthly_upload_gb": [300, 800, 1500],
            "sustained_share": [0.10, 0.25, 0.40],
            "conns": [300, 800, 1500],
            "peers": [150, 400, 800],
            "night_share": [0.15, 0.30, 0.45],
            "port_profile": [0.25, 0.50, 0.75],
        },
        "weights": {
            "uplink_ratio": 0.16,
            "daily_upload": 0.20,
            "monthly_upload": 0.18,
            "sustained_uplink": 0.18,
            "concurrency": 0.12,
            "night": 0.08,
            "port_profile": 0.08,
        },
    },
    "alerts": {
        "enabled": True,
        "daily_upload_gb": 60,
        "risk_score": 55,
        "cooldown_minutes": 180,
    },
    "token": "",
}


def data_dir() -> Path:
    """返回数据目录（自动创建）。依次尝试环境变量、fnOS 变量、用户目录、当前目录。"""
    env = os.environ.get("NETMETER_DATA_DIR")
    candidates = []
    if env:
        candidates.append(Path(env).expanduser())
    if os.environ.get("TRIM_PKGVAR"):
        candidates.append(Path(os.environ["TRIM_PKGVAR"]))
    candidates.append(Path.home() / ".local" / "share" / "netmeter")
    candidates.append(Path.cwd() / "netmeter-data")
    last_error = None
    for base in candidates:
        try:
            base.mkdir(parents=True, exist_ok=True)
            return base
        except OSError as exc:
            last_error = exc
    raise RuntimeError("无法创建数据目录，请设置 NETMETER_DATA_DIR：%s" % last_error)


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


class Config:
    """线程安全的配置对象，支持热更新。"""

    def __init__(self, directory: Path | None = None) -> None:
        self.dir = Path(directory) if directory else data_dir()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "config.json"
        self._lock = threading.RLock()
        self._data = copy.deepcopy(DEFAULT_CONFIG)
        self.token_path = self.dir / "access_token"
        self.load()
        self._ensure_token()

    # ------------------------------------------------------------------ io
    def load(self) -> dict:
        with self._lock:
            try:
                if self.path.exists():
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._data = _deep_merge(DEFAULT_CONFIG, raw)
            except (OSError, ValueError):
                # 配置损坏时回退到默认值，不阻断采样
                self._data = copy.deepcopy(DEFAULT_CONFIG)
            return self._data

    # --------------------------------------------------------------- token
    def _read_token_file(self) -> str:
        try:
            return self.token_path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _write_token_file(self, token: str) -> None:
        if not token:
            return
        tmp = self.token_path.with_suffix(".tmp")
        tmp.write_text(token, encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.token_path)
        os.chmod(self.token_path, 0o600)

    def _ensure_token(self) -> None:
        """令牌优先取环境变量/文件；都没有时生成随机值，绝不保留空令牌。"""
        env_token = os.environ.get("NETMETER_ACCESS_TOKEN", "").strip()
        file_token = self._read_token_file()
        current = str(self._data.get("token") or "").strip()
        token = env_token or file_token or current
        generated = False
        if not token:
            while True:
                token = secrets.token_urlsafe(24)
                if valid_access_token(token):
                    break
            generated = True
        self._data["token"] = token
        if generated or token != file_token:
            self._write_token_file(token)

    def save(self, data: dict | None = None) -> None:
        with self._lock:
            if data is not None:
                self._data = _deep_merge(DEFAULT_CONFIG, data)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
            self._write_token_file(str(self._data.get("token") or ""))

    # --------------------------------------------------------------- access
    def get(self, key: str, default=None):
        with self._lock:
            return self._data.get(key, default)

    def section(self, key: str) -> dict:
        with self._lock:
            value = self._data.get(key, {})
            return copy.deepcopy(value) if isinstance(value, dict) else {}

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, patch: dict) -> dict:
        """深合并补丁并落盘，返回新配置。"""
        with self._lock:
            merged = _deep_merge(self._data, patch or {})
            self._data = merged
            self.save()
            return copy.deepcopy(merged)
