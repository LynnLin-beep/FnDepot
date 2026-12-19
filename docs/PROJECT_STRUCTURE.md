# 项目结构说明

本仓库同时承担两个角色：

1. **应用开发仓库**：源码、单元测试、fnOS 包骨架与构建脚本；
2. **FnDepot V2 外部源仓库**：根目录的 `fnpack.json` 提供应用索引，FPK 与图标放在根目录 `netmeter/` 下。

FnDepot 客户端只读取根目录的 `fnpack.json` 及其中的 URL，不扫描源码目录；因此开发目录与发布目录可以共存。

## 顶层结构

```text
fnos_net/
├── fnpack.json                 # FnDepot V2 源索引（客户端入口）
├── netmeter/                   # 应用发布目录（与 FnDepot 示例一致，放在仓库根）
│   ├── ICON.PNG                # 64×64 图标
│   ├── ICON_256.PNG            # 256×256 图标（源索引使用此图）
│   ├── README.md               # 应用详情页 README
│   └── fpk/
│       └── netmeter-1.4.10.fpk
├── src/netmeter/               # 应用源码（纯标准库）
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py                  # serve / sample / report / demo / doctor / export
│   ├── config.py               # 配置读写
│   ├── flowclass.py            # 对端 IP -> 公网/内网分类
│   ├── owners.py               # ss 的 UID / cgroup / 进程 -> 服务归属
│   ├── procfs.py               # /proc/net/dev、默认路由、网卡地址
│   ├── risk.py                 # PCDN 风险模型
│   ├── sampler.py              # 采样线程
│   ├── sockets.py              # ss 解析、端口/网卡/分类/服务字节聚合
│   ├── store.py                # SQLite 存储、迁移、统计与服务排行查询
│   ├── web.py                  # HTTP 服务与 JSON API
│   └── static/                 # 前端（index.html / app.js / style.css / 图标）
├── fnpack/                     # fnOS 包骨架（由构建脚本填入源码）
│   ├── manifest                # 应用名、版本、平台、端口
│   ├── ICON.PNG / ICON_256.PNG # 包内图标（构建时同步到 netmeter/）
│   ├── config/                 # privilege / resource
│   ├── cmd/                    # 生命周期脚本 main / install / upgrade / uninstall / config
│   ├── wizard/                 # 安装向导（当前为空）
│   └── app/                    # ui/（桌面入口）、server/（构建时同步 src）、www/
├── scripts/
│   ├── build_fpk.py            # 同步源码 -> fnpack -> 校验 -> 输出 netmeter/ -> 更新 fnpack.json
│   ├── source_lib.py           # FnDepot V2 索引生成/校验
│   ├── validate_source.py      # 源索引与 FPK 一致性检查
│   └── make_icons.py           # 纯标准库生成图标
├── tests/                      # 单元、接口、界面、打包、FnDepot 源测试
├── tools/fnpack                # 官方 fnpack 1.3.3（Linux x86_64）
├── docs/PROJECT_STRUCTURE.md   # 本文件
├── README.md                   # 开发与使用文档
├── LICENSE
├── Makefile
```

## 各目录职责

| 目录/文件 | 是否进入 FPK | 是否被 FnDepot 读取 | 说明 |
| --- | --- | --- | --- |
| `src/netmeter/` | 是（构建时复制到 `app/server/`） | 否 | 应用源码与前端 |
| `fnpack/` | 是（作为包骨架） | 否 | manifest、生命周期脚本、权限 |
| `netmeter/` | 其中的 FPK 是产物 | 是 | 图标、README、安装包 |
| `fnpack.json` | 否 | 是 | FnDepot V2 索引 |
| `scripts/`、`tests/`、`docs/`、`tools/` | 否 | 否 | 开发、校验与文档 |

## FnDepot V2 索引如何生成

`scripts/build_fpk.py` 构建完成后会：

1. 校验 FPK 结构并计算 SHA256/大小；
2. 复制图标到 `netmeter/`；
3. 从 `fnpack/manifest` 读取 appname、版本、平台、端口、维护者、最低系统版本；
4. 更新根目录 `fnpack.json` 的 `apps.netmeter` 节点，写入：
   - `releases.<version>.packages.all.download_url`（相对路径）
   - `sha256`、`size`、`updated_at`、`changelog`
5. 保留已有历史版本与自定义字段（分类、预览图、来源信息）。

索引字段与来源：

| `fnpack.json` 字段 | 来源 |
| --- | --- |
| `apps.netmeter.display_name` / `desc` | `fnpack/manifest` |
| `platform` | `manifest.platform`（当前 `all`） |
| `service_port` | `manifest.service_port`（18473） |
| `run_as` | `config/privilege` 的 `defaults.run-as`（package） |
| `install_type` | `manifest.install_type`（空 = 用户选择存储卷） |
| `is_docker` | 固定 `false`（原生 Python 应用） |
| `categories` | 固定分类「系统工具」 |
| `icon_url` / `readme_url` | `netmeter/ICON_256.PNG`、`netmeter/README.md` |
| `releases.*.packages.all.*` | 构建产物实测 SHA256、字节数 |

## 发布新版本

```bash
# 1) 修改 src/netmeter/__init__.py 与 fnpack/manifest 的版本号
# 2) 构建并写入更新说明
python3 scripts/build_fpk.py --changelog "本版本更新内容"
# 3) 校验 FnDepot 规范（JSON、分类、sha256、size、FPK manifest）
python3 scripts/validate_source.py
# 4) 提交 fnpack.json 与新的 FPK
git add fnpack.json netmeter/fpk/netmeter-<version>.fpk
git commit -m "release: netmeter <version>"
```

> FnDepot 规范要求：已发布的「版本号 + 架构」文件视为不可变；修改安装包内容必须发布新版本，不能静默替换同版本文件。

## 校验覆盖

`scripts/validate_source.py` 检查：

- 根目录 `fnpack.json` 为严格 JSON、`schema_version` 为字符串 `"2"`；
- `source_info.name` / `author` 非空且不冒充 FnDepot；
- 应用键名与 FPK `appname` 一致；
- `categories` 属于九个固定分类且不超过两个；
- `platform`、`run_as`、`install_type`、`is_docker` 类型/取值合法；
- `icon_url`、`readme_url` 指向存在的文件且大小在建议范围内；
- 每个 `packages` 分支的 `download_url` 可解析，`size`、`sha256` 与实际 FPK 一致；
- FPK 内 manifest 的 `appname`、`version`、`platform` 与索引一致。
