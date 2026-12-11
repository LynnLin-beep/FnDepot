# 项目结构说明

本仓库同时承担两个角色：

1. **多应用开发仓库**：同一仓库内维护 NetMeter 与日摊两个 fnOS 应用；
2. **FnDepot V2 外部源仓库**：根目录 `fnpack.json` 提供两个应用的索引，FPK 与图标分别放在 `netmeter/`、`dailycost/` 下。

FnDepot 客户端只读取根目录 `fnpack.json` 及其中的相对 URL，不扫描源码目录；因此开发目录与发布目录可以共存。

## 顶层结构

```text
FnDepot/
├── fnpack.json                 # FnDepot V2 源索引（netmeter + dailycost）
├── netmeter/                   # NetMeter 发布目录
│   ├── ICON.PNG / ICON_256.PNG
│   ├── README.md
│   └── fpk/netmeter-1.3.0.fpk
├── dailycost/                  # 日摊发布目录
│   ├── ICON.PNG / ICON_256.PNG
│   ├── Preview/1..5.png
│   ├── README.md / RELEASE_NOTES.md
│   └── fpk/dailycost-1.2.2.fpk
├── src/netmeter/               # NetMeter 源码（纯标准库）
├── fnpack/                     # NetMeter fnOS 包骨架
├── scripts/                    # NetMeter 构建、图标、源索引生成与校验
├── tests/                      # NetMeter 测试
├── dev/                        # 日摊源码、测试、fnOS 包骨架与构建脚本
│   ├── src/dailycost/
│   ├── fnpack/
│   ├── scripts/
│   ├── tests/
│   └── tools/fnpack            # 日摊构建用的官方 fnpack
├── tools/fnpack                # NetMeter 构建用的官方 fnpack（本地，不提交）
├── docs/PROJECT_STRUCTURE.md
├── README.md
├── LICENSE
└── Makefile
```

## 各目录职责

| 目录/文件 | 是否进入 FPK | 是否被 FnDepot 读取 | 说明 |
| --- | --- | --- | --- |
| `src/netmeter/` | 是（复制到 `fnpack/app/server/`） | 否 | NetMeter 源码与前端 |
| `fnpack/` | 是（包骨架） | 否 | NetMeter manifest、生命周期脚本、权限 |
| `netmeter/` | FPK 是产物 | 是 | NetMeter 图标、README、安装包 |
| `dev/src/dailycost/` | 是（复制到 `dev/fnpack/app/server/`） | 否 | 日摊源码与前端 |
| `dev/fnpack/` | 是（包骨架） | 否 | 日摊 manifest、生命周期脚本、权限 |
| `dailycost/` | FPK 是产物 | 是 | 日摊图标、预览图、README、安装包 |
| `fnpack.json` | 否 | 是 | FnDepot V2 索引 |
| `scripts/`、`tests/`、`docs/`、`tools/` | 否 | 否 | NetMeter 开发、校验与文档 |
| `dev/` 下除 `dailycost/` 外的目录 | 否 | 否 | 日摊开发、校验与文档 |

> 两个应用共用根 `fnpack.json`，但各自保留独立的构建脚本与包骨架；`make build` 只构建 NetMeter，`make build-dailycost` 构建日摊，`make build-all` 两者都构建。

## FnDepot V2 索引如何生成

- NetMeter：`scripts/build_fpk.py` 调用 `scripts/source_lib.py`，只更新 `apps.netmeter`，保留 `apps.dailycost` 与已有历史版本。
- 日摊：`dev/scripts/build_fpk.py` 只更新 `apps.dailycost`，保留 `apps.netmeter` 与已有历史版本。

两个构建脚本都会写入：

- `releases.<version>.packages.all.download_url`（相对路径）
- `sha256`、`size`、`updated_at`、`changelog`
- 应用图标、README、预览图 URL

索引字段与来源（日摊）：

| `fnpack.json` 字段 | 来源 |
| --- | --- |
| `apps.dailycost.display_name` / `desc` | `dev/fnpack/manifest` |
| `platform` | `manifest.platform`（`all`） |
| `service_port` | `manifest.service_port`（8897） |
| `run_as` | `dev/fnpack/config/privilege` 的 `defaults.run-as` |
| `install_type` | `manifest.install_type`（空 = 用户选择存储卷） |
| `is_docker` | 固定 `false` |
| `categories` | 固定分类「生活服务」 |
| `icon_url` / `readme_url` | `dailycost/ICON_256.PNG`、`dailycost/README.md` |
| `preview_urls` | `dailycost/Preview/1..5.png` |
| `releases.*.packages.all.*` | 构建产物实测 SHA256、字节数 |

NetMeter 字段来源见其 `fnpack/manifest`；分类固定「系统工具」，端口 8899。

## 发布新版本

```bash
# NetMeter
python3 scripts/build_fpk.py --changelog "本版本更新内容"
python3 scripts/validate_source.py

# 日摊
make build-dailycost
make validate-source

# 两个应用一起校验
make validate-source
```

提交 `fnpack.json` 与新的 FPK。**已发布的「版本号 + 架构」文件视为不可变；修改安装包内容必须发布新版本，不能静默替换同版本文件。**

## 校验覆盖

`scripts/validate_source.py` 检查：

- 根目录 `fnpack.json` 为严格 JSON、`schema_version` 为字符串 `"2"`；
- `source_info.name` / `author` 非空且不冒充 FnDepot；
- 每个应用键名与对应 FPK `appname` 一致；
- `categories` 属于九个固定分类且不超过两个；
- `platform`、`run_as`、`install_type`、`is_docker` 类型/取值合法；
- `icon_url`、`readme_url`、`preview_urls` 指向存在的文件；
- 每个 `packages` 分支的 `download_url` 可解析，`size`、`sha256` 与实际 FPK 一致；
- FPK 内 manifest 的 `appname`、`version`、`platform` 与索引一致。

`dev/scripts/validate_source.py` 使用日摊侧的独立实现再校验一次同一份根索引。
