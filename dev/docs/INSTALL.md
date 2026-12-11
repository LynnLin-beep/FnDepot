# 安装与排障

## 1. 安装前确认

- fnOS ≥ 0.9.27；
- x86_64 或 ARM64 均可（应用为纯 Python，无二进制依赖）；
- 系统自带 `python3`（3.8+）与 `sqlite3` 模块；
- 8897 端口未被其他应用占用。

在 NAS 上自检：

```bash
python3 -V
python3 -c "import sqlite3; print(sqlite3.sqlite_version)"
ss -ltn | grep 8897 || echo "8897 空闲"
```

## 2. 安装 FPK

**从 FnDepot 应用源安装**：在 FnDepot 客户端添加本仓库地址（`https://github.com/LynnLin-beep/FnDepot`），同步后在「生活服务」中安装。

**手动安装**：

1. 把 `dailycost/fpk/dailycost-1.2.2.fpk` 传到 NAS；
2. 打开 fnOS「应用中心 → 手动安装」，选择该文件；
3. 选择存储卷，等待安装完成（无需填写向导）；
4. 在桌面或应用中心打开「日摊」。

命令行安装（开发机或 SSH）：

```bash
appcenter-cli install-fpk dailycost/fpk/dailycost-1.2.2.fpk
```

开发模式可直接从目录安装（无需打包）：

```bash
cd dev/fnpack
appcenter-cli install-dev .
```

> 当前仓库里的 FPK 使用 `fnpack build --nosign` 构建，属于**未签名包**，适合本地 / 自用安装。若要上架飞牛应用中心，需要用开发者证书重新签名（`cd dev && python3 scripts/build_fpk.py --signed`）。

## 3. 文件位置

| 内容 | 路径 |
| --- | --- |
| 应用代码 | `$TRIM_APPDEST/server/dailycost/` |
| 数据库 | `$TRIM_PKGVAR/dailycost.db`（通常 `/vol*/@appdata/dailycost/`） |
| 日志 | `$TRIM_PKGVAR/dailycost.log` |
| PID | `$TRIM_PKGVAR/dailycost.pid` |

卸载不会删除数据库；重装后自动继续使用。要彻底清理：

```bash
# 先卸载应用，再删除数据目录（注意替换实际卷路径）
rm -rf /vol1/@appdata/dailycost
```

## 4. 常用命令

```bash
# 状态 / 启停（在 NAS 上，以应用用户或 root 执行）
TRIM_PKGVAR=/vol1/@appdata/dailycost bash /path/to/dev/fnpack/cmd/main status
TRIM_PKGVAR=/vol1/@appdata/dailycost bash /path/to/dev/fnpack/cmd/main start
TRIM_PKGVAR=/vol1/@appdata/dailycost bash /path/to/dev/fnpack/cmd/main stop

# 环境自检（源码运行时，先进入 dev）
cd dev
PYTHONPATH=src python3 -m dailycost doctor --data-dir /vol1/@appdata/dailycost

# 备份
PYTHONPATH=src python3 -m dailycost export --data-dir /vol1/@appdata/dailycost --format json > backup.json
```

## 5. 修改端口

默认 8897。如需修改，三处必须一致：

1. `dev/fnpack/manifest` 的 `service_port`；
2. `dev/fnpack/app/ui/config` 里 `dailycost.main.port`；
3. 若用反向代理，同步代理目标。

改完重新 `cd dev && python3 scripts/build_fpk.py` 并安装新版本。

## 6. 常见问题

**打开是空白页 / iframe 一直转圈**

- 确认应用状态为「运行中」；
- 浏览器直接访问 `http://<NAS-IP>:8897/api/health`，应返回 JSON；
- 看日志：`tail -n 100 $TRIM_PKGVAR/dailycost.log`；
- 若端口被占用，日志会有「端口 8897 已被占用」。

**启动失败：未找到 python3**

fnOS 一般自带 Python；若被精简，请在系统设置中启用或安装 Python 3，再重装应用。

**数据会丢吗？**

升级与卸载都不会删除 `dailycost.db`。真正会丢数据的操作只有「设置 → 清空全部数据」，以及手动删除该文件。建议定期导出 JSON 备份。

**能多个人一起用吗？**

v1 是单账本、单实例；同一台 NAS 的所有访问者看到同一份数据。没有登录与权限隔离，建议只在内网使用。

**手机能装吗？**

不需要装 App。手机浏览器访问 `http://<NAS-IP>:8897` 即可，界面已适配；也可以从 fnOS 手机端打开桌面入口。
