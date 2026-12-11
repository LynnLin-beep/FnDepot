# 开发说明

这是「日摊 · 生活成本账本」的源码与打包工程。上架产物（图标、预览图、README、FPK、源索引）在仓库根目录的 [`dailycost/`](../dailycost)，本目录只负责开发、测试与构建。

## 环境

- Python 3.8+（fnOS 自带 python3 即可），标准库 `sqlite3`
- Node.js 18+（仅前端一致性测试；Playwright 仅用于截图/E2E）
- 官方 `fnpack` 1.3.3 已放在 `tools/fnpack`，也可自行安装到 PATH

## 常用命令

```bash
cd dev

make test          # 125 条 Python 测试（计算 / 存储 / 接口 / 打包 / UI 静态检查）
make test-js       # 94 组向量、5247 个字段：calc.js vs calc.py
make validate      # FnDepot V2 源索引校验（根目录 fnpack.json）
make icons         # 生成 64 / 256 图标
make build         # 同步源码 → fnpack build --nosign → 更新 ../dailycost 与 ../fnpack.json
make run           # 本地服务 http://127.0.0.1:8897
make demo          # 写入示例数据到 dev/dailycost-data
```

也可以直接运行：

```bash
PYTHONPATH=src python3 -m dailycost serve --data-dir ./dailycost-data --port 8897
```

## 目录

```text
dev/
├── src/dailycost/
│   ├── calc.py            # 纯函数计算引擎（折旧 / 电费 / 回本 / 汇总 / 曲线）
│   ├── store.py           # SQLite 存储、设置、导入导出、示例数据
│   ├── web.py             # 标准库 HTTP 服务 + JSON API + 静态资源
│   ├── cli.py             # serve / demo / doctor / export
│   └── static/            # index.html / style.css / app.js / calc.js
├── fnpack/                # fnOS 包骨架
│   ├── manifest
│   ├── cmd/               # start / stop / install / upgrade / uninstall
│   ├── config/            # privilege / resource
│   └── app/ui/            # 桌面入口与图标
├── tests/                 # 单元、接口、打包、UI、JS 一致性、E2E
├── scripts/
│   ├── build_fpk.py       # 构建并发布到 ../dailycost 与 ../fnpack.json
│   ├── validate_source.py # FnDepot V2 索引校验
│   ├── make_icons.py      # 纯标准库 PNG 图标
│   ├── gen_calc_vectors.py
│   └── screenshot.mjs
├── docs/                  # 设计说明 / 安装排障 / 截图
└── tools/fnpack           # 官方 fnpack 1.3.3
```

## 构建产物去哪

`python3 scripts/build_fpk.py` 会：

1. 把 `src/dailycost` 同步到 `fnpack/app/server/dailycost`；
2. 校验 manifest / 图标 / 静态资源；
3. 调用 `fnpack build --nosign`；
4. 复制 FPK 到 `../dailycost/fpk/dailycost-<version>.fpk`；
5. 更新 `../fnpack.json` 的 `releases`（changelog / updated_at / SHA256 / size）。

重新构建会生成新的 SHA256（未签名包包含时间戳），提交前请把 FPK 与 `fnpack.json` 一起提交。

## 截图与端到端

```bash
# 首次需要 Playwright 浏览器（仅开发机）
PLAYWRIGHT_BROWSERS_PATH=.browsers npx playwright install chromium

PLAYWRIGHT_BROWSERS_PATH=.browsers node scripts/screenshot.mjs
PLAYWRIGHT_BROWSERS_PATH=.browsers node tests/ui_e2e.mjs http://127.0.0.1:18899
```

截图输出到 `dev/screenshots/`（已忽略）。需要更新应用预览图时，把选中的截图复制到 `../dailycost/Preview/`。

## 发布前检查

- [ ] `make test-all` 全绿
- [ ] `make validate` 通过
- [ ] `../dailycost/RELEASE_NOTES.md` 已更新
- [ ] `../fnpack.json` 的 version / sha256 / size 与 FPK 一致
- [ ] `../dailycost/Preview/` 截图与新版界面一致

更多：[设计说明](docs/design.md) · [安装与排障](docs/INSTALL.md)
